# -*- coding: utf-8 -*-
"""AGD200 原生力控模式完整流程实验：单连接，一次跑完。

依据 Agito-AAmotion 用户编程手册 v1.1.0 §14.2（p85-87）的官方 8 步示例：

  1  GoToForceMode()
  2  ForceCurr_SetMotion(3350, 0, 5000)
  3  ForceCurr_SetSlowApproache(1000, 3000, 0, 1)
  4  ForceCurr_SetForceTunePID(80000, 30, 2000, 400, 100)
  5  ForceCurr_SetCurrModeSWTrigSrc(3100, 1, 5)
  6  ForceCurr_SetForceCmdSource(1, [2000]*4, [500]*4, [500,200,300,0])
  7  ForceCurr_SetRetractMotion(0, 20000)
  8  Begin()

8 步前后补上安全步骤：回位置模式 → 停 → 清故障 → 使能确认 → 禁能 →
8 步配置 → 读回参数 → 使能 → 监控 N 秒 → 收尾（停 / 退位置模式 / 禁能）。

用法：
  python force_mode_full_test.py                     预检：连上只读当前状态，打印将执行的参数
  python force_mode_full_test.py --yes               真正一次跑完
  python force_mode_full_test.py --yes --watch 5     监控 5 秒
  python force_mode_full_test.py --yes --abs-target 0 --pid 80000,30,2000,400,100

安全约定：
  - 默认 dry-run，任何写操作都要 --yes；
  - 全程一条 TCP 会话（若常驻 shell 占着控制器，连接会失败并给出提示）；
  - 实验期间把 AMaxVel 压到 20000 counts/s（约 1 mm/s，--max-vel 可改），收尾恢复；
  - 任一步报错或监控期间出现非零故障，立刻 Stop → GoToPosMode → 禁能；
  - FW 3.0.42 实测：手册第 6 步 ForceCurr_SetForceCmdSource 调用成功但参数
    不落地（ForceCmdSrc 读回仍为 0），脚本自动改用寄存器写 ForceCmdSrc /
    ForceCmdSlope / ForceCmdHTime / ForceCmdVal，两条路径都记进日志；
  - 手册里的位置数值是示例值，不保证适配本机坐标。跑之前务必用 dry-run
    核对当前 APos 与软限位，必要时用 --abs-target / --trig-pos 改成本机值。

输出：控制台逐步摘要 + data/force_mode_full_<时间戳>.json（每步快照与故障码）
      监控数据另存 data/force_mode_watch_<时间戳>.csv
"""

import argparse
import csv
import json
import os
import sys
import time
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "api_bridge"))
import agito_bridge as ab

DATA_DIR = os.path.join(_HERE, "data")

# 手册 §14.2 示例原值。改参数用命令行选项，不在这里偷改。
MANUAL_DEFAULTS = {
    "abs_target": 3350,
    "speed": 5000,
    "slow_speed": 1000,
    "slow_pos": 3000,
    "slow_dir": 0,
    "slow_on": 1,
    "pid": (80000, 30, 2000, 400, 100),
    "trig_pos": 3100,
    "trig_dir": 1,
    "trig_err": 5,
    "trig_ain": 0,          # 手册示例只传 3 个；这是 pythonnet 不支持省略时的回落值
    "cmd_src": 1,           # 1 = 调度力命令，绕开模拟输入悬空问题
    "slope": (2000, 2000, 2000, 2000),
    "htime": (500, 500, 500, 500),
    "cmdval": (500, 200, 300, 0),
    "retract_target": 0,
    "retract_speed": 20000,
}

SNAP_KEYS = [
    "APos", "AConFlt", "AMotorOn", "AControlMode", "AMotionStat",
    "AForce", "AForceRef", "AForceErr", "AMotorCurr",
    "ARevPLim", "AFwdPLim", "AMaxVel",
]
FORCE_READBACK_KEYS = [
    "AForceGain", "AForceKi", "AForceKd", "AForceFFW", "AForceVelFFW",
    "AForceCmdSrc", "AForceRefFilt", "AForcePosErrTh", "AForceAInTh",
    "AMaxForceErr", "AMaxForceErrOL", "AForceCmdVal[1]", "AForceCmdVal[2]",
    "AForceCmdVal[3]", "AForceCmdVal[4]",
]


class StepFailed(RuntimeError):
    pass


def parse_ints(text):
    return tuple(int(x.strip()) for x in str(text).split(",") if x.strip())


def iarr(values):
    """List[int] -> System.Int32[]，手册 API 的 int[] 参数必须这样传。"""
    from System import Array, Int32
    return Array[Int32]([int(v) for v in values])


class Runner:
    def __init__(self, api, ct, ar, ctl, args, cfg):
        self.api, self.ct, self.ar, self.ctl = api, ct, ar, ctl
        self.args, self.cfg = args, cfg
        self.records = []
        self.watch_rows = []
        self.final_ok = False
        self.saved_maxvel = None
        self.started = datetime.now()

    # ---------- 基础读写 ----------
    def rd(self, key):
        return ab.read_value(self.api, self.ctl, key)

    def raw(self, key):
        return self.rd(key).get("raw")

    def num(self, key):
        return self.rd(key).get("value")

    def wr(self, cmd):
        ok, resp = ab.action(self.api, self.ctl, cmd)
        if not ok:
            raise StepFailed("写命令被拒：%s → %s" % (cmd, str(resp).strip()))
        return {"cmd": cmd, "response": str(resp).strip()}

    def call(self, name, *params):
        fn = getattr(self.api, name, None)
        if fn is None:
            raise StepFailed("API 上不存在方法 %s" % name)
        try:
            res = fn(self.ctl, self.ar.A, *params)
            return {"method": name, "params": [str(p) for p in params],
                    "return": str(res)}
        except Exception as exc:
            raise StepFailed("调用 %s 失败：%s: %s" % (name, type(exc).__name__, exc))

    def call_fallback(self, name, first, second):
        """手册示例常省略可选参数；pythonnet 若不接受，补默认值重试一次。"""
        try:
            return self.call(name, *first)
        except StepFailed as exc:
            detail = self.call(name, *second)
            detail["fallback_from"] = str(exc)
            return detail

    def snap(self):
        return {k: self.rd(k) for k in SNAP_KEYS}

    def brief(self, snap):
        def v(k):
            r = snap.get(k, {})
            return r.get("raw") if r.get("ok") else "ERR"
        return ("pos=%s fault=%s motor=%s mode=%s force=%s" %
                (v("APos"), v("AConFlt"), v("AMotorOn"),
                 v("AControlMode"), v("AForce")))

    # ---------- 步骤框架 ----------
    def do(self, idx, title, fn):
        rec = {"step": idx, "title": title,
               "time": datetime.now().strftime("%H:%M:%S.%f")[:-3]}
        try:
            rec["detail"] = fn()
            rec["ok"] = True
            flag = "OK "
        except Exception as exc:
            rec["ok"] = False
            rec["error"] = "%s: %s" % (type(exc).__name__, exc)
            flag = "FAIL"
        rec["snapshot"] = self.snap()
        self.records.append(rec)
        print("[%s] %02d %s" % (flag, idx, title), flush=True)
        print("      %s" % self.brief(rec["snapshot"]), flush=True)
        if rec.get("detail"):
            print("      %s" % json.dumps(rec["detail"], ensure_ascii=False), flush=True)
        if not rec["ok"]:
            print("      !! %s" % rec["error"], flush=True)
            raise StepFailed(rec["error"])
        return rec["detail"]

    # ---------- 具体步骤 ----------
    def limit_speed(self):
        """实验期间压住最高速度。

        空载时力反馈为 0，而力环增益是 80000，一旦进入力控，输出可能直接饱和。
        把 AMaxVel 压到 20000 counts/s（约 1 mm/s），即使力环打满，动子也只能
        慢慢走。不能压得更低：500 时使能瞬间的正常起步就会触发 1019 速度过高。
        """
        self.saved_maxvel = self.num("AMaxVel")
        target = int(self.args.max_vel)
        if target > 0 and self.saved_maxvel is not None and self.saved_maxvel > target:
            self.wr("AMaxVel=%d" % target)
            time.sleep(0.1)
        return {"before": self.saved_maxvel, "now": self.num("AMaxVel"),
                "limit": target}

    def set_cmd_source(self):
        """手册第 6 步：配置力指令源与四段调度力。

        FW 3.0.42 实测：ForceCurr_SetForceCmdSource 调用返回成功，但
        ForceCmdSrc / ForceCmdVal 读回仍为 0（参数没落地）。因此调完必须读回，
        不一致就走寄存器直接写。两条路都记进日志，便于以后判断固件版本差异。
        """
        c = self.cfg
        detail = {}
        try:
            detail["api"] = self.call(
                "ForceCurr_SetForceCmdSource", c["cmd_src"],
                iarr(c["slope"]), iarr(c["htime"]), iarr(c["cmdval"]))
        except StepFailed as exc:
            detail["api_error"] = str(exc)
        time.sleep(0.1)

        if self.num("AForceCmdSrc") != c["cmd_src"]:
            writes = ["AForceCmdSrc=%d" % c["cmd_src"]]
            for i, v in enumerate(c["slope"], 1):
                writes.append("AForceCmdSlope[%d]=%d" % (i, v))
            for i, v in enumerate(c["htime"], 1):
                writes.append("AForceCmdHTime[%d]=%d" % (i, v))
            for i, v in enumerate(c["cmdval"], 1):
                writes.append("AForceCmdVal[%d]=%d" % (i, v))
            detail["fallback_writes"] = [self.wr(x) for x in writes]
            detail["note"] = ("ForceCurr_SetForceCmdSource 未落地，"
                              "已用寄存器直接写入")

        detail["readback"] = {k: self.raw(k) for k in (
            "AForceCmdSrc", "AForceCmdSlope[1]", "AForceCmdHTime[1]",
            "AForceCmdVal[1]", "AForceCmdVal[2]",
            "AForceCmdVal[3]", "AForceCmdVal[4]")}
        if str(detail["readback"]["AForceCmdSrc"]) != str(c["cmd_src"]):
            raise StepFailed("ForceCmdSrc 仍为 %s，期望 %s"
                             % (detail["readback"]["AForceCmdSrc"], c["cmd_src"]))
        return detail

    def clear_fault(self):
        f = self.num("AConFlt")
        if f == 0:
            return {"note": "当前无故障"}
        ok, resp = ab.action(self.api, self.ctl, "AClearFlt")
        time.sleep(0.2)
        after = self.num("AConFlt")
        steps = [{"cmd": "AClearFlt", "ok": bool(ok), "response": str(resp).strip()}]
        if after != 0:
            # 已知回落：ConFlt 在下次使能时自动清除
            self.wr("AMotorOn=1")
            time.sleep(0.4)
            self.wr("AMotorOn=0")
            time.sleep(0.3)
            steps.append({"cmd": "AMotorOn=1 → 0（使能即清 ConFlt）", "ok": True})
            after = self.num("AConFlt")
        if after != 0:
            raise StepFailed("清故障后 AConFlt 仍为 %s" % after)
        return {"steps": steps, "before": f, "after": after}

    def enable_check(self):
        pos0 = self.num("APos")
        self.wr("AMotorOn=1")
        time.sleep(0.5)
        snap = self.snap()
        f = snap["AConFlt"].get("value")
        on = snap["AMotorOn"].get("value")
        pos1 = snap["APos"].get("value")
        if on != 1:
            raise StepFailed("使能后 AMotorOn=%s" % on)
        if f not in (0, None):
            raise StepFailed("使能后报故障 %s（%s）" %
                             (f, ab.CONFLT_TEXT.get(f, "未收录")))
        if pos0 is not None and pos1 is not None and abs(pos1 - pos0) > 2000:
            raise StepFailed("使能瞬间位移 %d counts，轴不正常" % (pos1 - pos0))
        return {"pos_before": pos0, "pos_after": pos1, "fault": f}

    def readback(self):
        vals = {k: self.raw(k) for k in FORCE_READBACK_KEYS}
        # ForceCmdSrc 已在 set_cmd_source 里兜底并校验过，这里只看力环增益。
        try:
            gain = int(vals.get("AForceGain"))
        except (TypeError, ValueError):
            raise StepFailed("ForceGain 读回为 %s，无法确认力环比例作用"
                             % vals.get("AForceGain"))
        if gain <= 0:
            raise StepFailed("ForceGain 读回为 %d，力环无比例作用" % gain)
        return vals

    def enable_after_begin(self):
        self.wr("AMotorOn=1")
        time.sleep(0.6)
        snap = self.snap()
        return snap

    def watch(self):
        seconds = float(self.args.watch)
        if seconds <= 0:
            return {"note": "跳过监控"}
        n = max(1, int(seconds / 0.2))
        t0 = time.time()
        fault_seen = []
        for i in range(n):
            row = {"t_s": round(time.time() - t0, 3)}
            for k in ("APos", "AConFlt", "AMotorOn", "AControlMode",
                      "AMotionStat", "AForce", "AForceRef", "AForceErr",
                      "AMotorCurr"):
                row[k] = self.raw(k)
            self.watch_rows.append(row)
            f = self.num("AConFlt")
            if f not in (0, None):
                fault_seen.append({"t_s": row["t_s"], "code": f,
                                   "text": ab.CONFLT_TEXT.get(f, "未收录")})
                print("      !! 监控中报故障 %s（%s）" %
                      (f, ab.CONFLT_TEXT.get(f, "未收录")), flush=True)
                break
            if i % 5 == 0:
                print("      t=%.1fs %s" % (row["t_s"], self.brief(self.snap())),
                      flush=True)
            time.sleep(0.2)
        return {"duration_s": round(time.time() - t0, 2),
                "samples": len(self.watch_rows),
                "faults": fault_seen,
                "last": self.watch_rows[-1] if self.watch_rows else None}

    # ---------- 主流程 ----------
    def run(self):
        c = self.cfg
        self.do(0, "限制最高速度（安全闸）", self.limit_speed)
        self.do(1, "回位置模式", lambda: self.call("GoToPosMode"))
        self.do(2, "停止", lambda: self.wr("AStop"))
        self.do(3, "清故障", self.clear_fault)
        self.do(4, "使能并确认轴正常", self.enable_check)
        self.do(5, "禁能（准备进力控模式）", lambda: self.wr("AMotorOn=0"))
        time.sleep(0.2)

        self.do(6, "[手册 1] GoToForceMode", lambda: self.call("GoToForceMode"))
        self.do(7, "[手册 2] ForceCurr_SetMotion",
                lambda: self.call_fallback(
                    "ForceCurr_SetMotion",
                    (c["abs_target"], 0, c["speed"]),
                    (c["abs_target"], None, c["speed"], None, None)))
        self.do(8, "[手册 3] ForceCurr_SetSlowApproache",
                lambda: self.call("ForceCurr_SetSlowApproache",
                                  c["slow_speed"], c["slow_pos"],
                                  c["slow_dir"], c["slow_on"]))
        self.do(9, "[手册 4] ForceCurr_SetForceTunePID",
                lambda: self.call("ForceCurr_SetForceTunePID", *c["pid"]))
        self.do(10, "[手册 5] ForceCurr_SetCurrModeSWTrigSrc",
                lambda: self.call_fallback(
                    "ForceCurr_SetCurrModeSWTrigSrc",
                    (c["trig_pos"], c["trig_dir"], c["trig_err"]),
                    (c["trig_pos"], c["trig_dir"], c["trig_err"], c["trig_ain"])))
        self.do(11, "[手册 6] ForceCurr_SetForceCmdSource（含寄存器兜底）",
                self.set_cmd_source)
        self.do(12, "[手册 7] ForceCurr_SetRetractMotion",
                lambda: self.call("ForceCurr_SetRetractMotion",
                                  c["retract_target"], c["retract_speed"]))
        self.do(13, "[手册 8] Begin（提交配置）",
                lambda: self.call("Begin"))
        self.do(14, "读回力控参数", self.readback)
        self.do(15, "使能（观察是否报 1046）", self.enable_after_begin)
        watch = self.do(16, "监控 %g 秒" % float(self.args.watch), self.watch)

        final = self.snap()
        self.final_ok = (final["AConFlt"].get("value") in (0, None)
                         and final["AMotorOn"].get("value") == 1
                         and not watch.get("faults"))
        return {"final": final, "watch": watch,
                "verdict": ("力控模式已进入且监控期间无故障" if self.final_ok
                            else "力控模式进入后仍有故障，见各步快照")}

    # ---------- 收尾 ----------
    def cleanup(self):
        actions = []
        try:
            ok, resp = ab.action(self.api, self.ctl, "AStop")
            actions.append({"cmd": "AStop", "ok": bool(ok),
                            "response": str(resp).strip()})
        except Exception as exc:
            actions.append({"cmd": "AStop", "error": str(exc)})
        # --stay 只在实验成功时生效；中途失败一律退回安全状态。
        if not self.args.stay or not self.final_ok:
            try:
                r = self.call("GoToPosMode")
                actions.append({"cmd": "GoToPosMode", "ok": True, "detail": r})
            except Exception as exc:
                actions.append({"cmd": "GoToPosMode", "error": str(exc)})
            try:
                actions.append({"cmd": "AMotorOn=0",
                                "detail": self.wr("AMotorOn=0")})
            except Exception as exc:
                actions.append({"cmd": "AMotorOn=0", "error": str(exc)})

        if self.saved_maxvel is not None:
            if self.args.stay and self.final_ok:
                actions.append({"note": "保持 --stay，MaxVel 仍为 %s，"
                                        "收工前手动恢复为 %s"
                                % (self.num("AMaxVel"), self.saved_maxvel)})
            else:
                try:
                    actions.append({"cmd": "AMaxVel=%d" % self.saved_maxvel,
                                    "detail": self.wr("AMaxVel=%d"
                                                      % self.saved_maxvel)})
                except Exception as exc:
                    actions.append({"cmd": "AMaxVel", "error": str(exc)})
        time.sleep(0.3)
        return actions

    def save(self, result):
        os.makedirs(DATA_DIR, exist_ok=True)
        ts = self.started.strftime("%Y%m%d_%H%M%S")
        jpath = os.path.join(DATA_DIR, "force_mode_full_%s.json" % ts)
        payload = {
            "started": self.started.isoformat(timespec="seconds"),
            "finished": datetime.now().isoformat(timespec="seconds"),
            "ip": self.args.ip,
            "dry_run": not self.args.yes,
            "config": {k: list(v) if isinstance(v, tuple) else v
                       for k, v in self.cfg.items()},
            "steps": self.records,
            "result": result,
            "cleanup": getattr(self, "cleanup_actions", []),
        }
        with open(jpath, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        cpath = None
        if self.watch_rows:
            cpath = os.path.join(DATA_DIR, "force_mode_watch_%s.csv" % ts)
            with open(cpath, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=list(self.watch_rows[0]))
                w.writeheader()
                w.writerows(self.watch_rows)
        return jpath, cpath


def build_parser():
    d = MANUAL_DEFAULTS
    p = argparse.ArgumentParser(description="AGD200 原生力控模式完整流程实验")
    p.add_argument("--ip", default=ab.DEFAULT_IP)
    p.add_argument("--yes", action="store_true", help="真正下发；不加只做预检")
    p.add_argument("--stay", action="store_true",
                   help="结束后保持使能与力控模式（默认收尾会退位置模式并禁能）")
    p.add_argument("--watch", type=float, default=3.0, help="Begin 后监控秒数，0=跳过")
    p.add_argument("--max-vel", type=int, default=20000,
                   help="实验期间 AMaxVel 上限，默认 20000 counts/s（约 1 mm/s）；0=不改")
    p.add_argument("--abs-target", type=int, default=d["abs_target"])
    p.add_argument("--speed", type=int, default=d["speed"])
    p.add_argument("--slow-speed", type=int, default=d["slow_speed"])
    p.add_argument("--slow-pos", type=int, default=d["slow_pos"])
    p.add_argument("--slow-dir", type=int, default=d["slow_dir"])
    p.add_argument("--slow-on", type=int, default=d["slow_on"])
    p.add_argument("--pid", default=",".join(str(x) for x in d["pid"]),
                   help="Kp,Ki,Kd,FFW,VelFFW，手册示例 80000,30,2000,400,100")
    p.add_argument("--trig-pos", type=int, default=d["trig_pos"])
    p.add_argument("--trig-dir", type=int, default=d["trig_dir"])
    p.add_argument("--trig-err", type=int, default=d["trig_err"])
    p.add_argument("--trig-ain", type=int, default=d["trig_ain"],
                   help="pythonnet 不接受 3 参数重载时的回落值")
    p.add_argument("--cmd-src", type=int, default=d["cmd_src"])
    p.add_argument("--slope", default=",".join(str(x) for x in d["slope"]))
    p.add_argument("--htime", default=",".join(str(x) for x in d["htime"]))
    p.add_argument("--cmdval", default=",".join(str(x) for x in d["cmdval"]))
    p.add_argument("--retract-target", type=int, default=d["retract_target"])
    p.add_argument("--retract-speed", type=int, default=d["retract_speed"])
    return p


def config_from(args):
    return {
        "abs_target": args.abs_target, "speed": args.speed,
        "slow_speed": args.slow_speed, "slow_pos": args.slow_pos,
        "slow_dir": args.slow_dir, "slow_on": args.slow_on,
        "pid": parse_ints(args.pid),
        "trig_pos": args.trig_pos, "trig_dir": args.trig_dir,
        "trig_err": args.trig_err, "trig_ain": args.trig_ain,
        "cmd_src": args.cmd_src,
        "slope": parse_ints(args.slope), "htime": parse_ints(args.htime),
        "cmdval": parse_ints(args.cmdval),
        "retract_target": args.retract_target,
        "retract_speed": args.retract_speed,
    }


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args = build_parser().parse_args()
    cfg = config_from(args)

    print("AGD200 力控模式完整流程实验 | %s | %s" %
          (args.ip, "执行" if args.yes else "预检（dry-run）"))
    print("手册示例参数：%s" % json.dumps(
        {k: list(v) if isinstance(v, tuple) else v for k, v in cfg.items()},
        ensure_ascii=False))
    print("顺序：回位置模式 → 停 → 清故障 → 使能确认 → 禁能 → "
          "GoToForceMode → 6 项配置 → Begin → 读回 → 使能 → 监控 → 收尾\n")

    with ab.session(args.ip) as (api, ct, ar, ctl, connected):
        if not connected:
            print("连接失败：%s" % ab.connection_hint())
            return 1
        runner = Runner(api, ct, ar, ctl, args, cfg)
        before = runner.snap()
        print("当前状态：%s" % runner.brief(before))
        print("软限位：%s ~ %s，MaxVel=%s\n" %
              (before["ARevPLim"].get("raw"), before["AFwdPLim"].get("raw"),
               before["AMaxVel"].get("raw")))

        if not args.yes:
            print("预检完成，未下发任何写命令。确认位置/限位无误后加 --yes 执行。")
            return 0

        result = None
        try:
            result = runner.run()
        except StepFailed as exc:
            result = {"verdict": "流程中断：%s" % exc, "error": str(exc)}
            print("\n流程中断：%s" % exc)
        finally:
            runner.cleanup_actions = runner.cleanup()
            print("\n收尾：%s" % json.dumps(
                runner.cleanup_actions, ensure_ascii=False))
            jpath, cpath = runner.save(result or {"verdict": "未完成"})
            print("日志：%s" % jpath)
            if cpath:
                print("监控：%s" % cpath)
            print("结论：%s" % (result or {}).get("verdict", "未完成"))
        return 0 if runner.final_ok else 4


if __name__ == "__main__":
    sys.exit(main())
