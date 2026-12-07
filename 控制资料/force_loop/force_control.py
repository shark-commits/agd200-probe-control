# -*- coding: utf-8 -*-
"""位置模式力闭环：CMCU-06A 读应变 -> AGD200 Jog 补偿。

架构照 2025 级学长 controller/Form1.cs 的两阶段状态机：
  SeekingContact  恒速下探，直到判定接触
  Tracking        比例控制：低于下限下压、高于上限上退，区间内不动

为什么不自己连 AGD200：
  AGD200 只留一个 TCP 会话，程序退出时若释放不干净，下一条命令一律被拒，
  只能断电恢复（今天反复踩到）。所以控制器连接由常驻 shell 独占，
  本程序只通过 127.0.0.1:9123 发指令。附带好处是 shell 常驻，
  使能状态不会因本程序退出而丢失，轴不会自己滑走。

启动顺序：
  1) python agito_bridge.py shell --port 9123     （另一个终端，保持运行）
  2) python force_control.py approach / run

方向约定（本机实测）：负速度 = 位置减小 = 向下；正速度 = 向上。
判接触看应变变化率（漂移 0.04~0.08 με/s，真接触实测 59 με/s）。
"""
import argparse
import csv
import json
import os
import socket
import sys
import time

import serial

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "ccmu06a"))

from read_ccmu import read_regs, to_signed32, crc16   # noqa: E402

COM_PORT = "COM7"
BAUD = 9600
SHELL_ADDR = ("127.0.0.1", 9123)
MARKER = b"\n__AGITO_END__\n"

# ==================== 目标与增益 ====================
# 目标以「压入量」计（正数）：压入量 = 应变相对零点的变化量，正数表示已受力。
#
# 力↔应变的口径（2026-11-24 更新，依据邹映轩《初步仿真》2026-11-19）：
#   新结构 Ti-6Al-4V 柔性铰链 + 钨钢探针，10 mN 载荷下
#       上片 −15.86 με / 下片 +15.84 με，尖端合位移 4.459 μm
#   → 等效刚度 10/4.459 = 2 243 N/m（旧结构的 5 954.5 N/m 已作废）
#   → 单片口径：10 / 15.86 = 0.631 mN/με
#   → 差分口径：10 / 31.70 = 0.316 mN/με
#   两者差 2 倍，取决于 CMCU-06A 按单片还是按半桥差分换算，**尚未标定**。
#
# 默认取 0.631（单片口径）：若实际是差分口径，程序会把力控偏小（欠载），
# 比取 0.316 而实际是单片口径（超载一倍、可能压坏探针）安全。
# 标定方法见操作手册 5.1 节：1 g 砝码（9.8 mN）读数 ≈15 με → 单片；≈31 με → 差分。
M_PER_UE = 0.631          # mN/με，待砝码标定后改为实测值
DEFAULT_M_PER_UE = M_PER_UE   # 记住出厂默认，用于提示「是否已标定」
TARGET_MN = 5.0           # 目标接触力 mN
TARGET_BAND = 0.25        # 目标带半宽，占目标力的比例（±25%）
DEADBAND = 0.05           # 死区半宽，占目标力的比例（±5%）

TARGET_MIN = TARGET_MN / M_PER_UE * (1 - TARGET_BAND)
TARGET_MAX = TARGET_MN / M_PER_UE * (1 + TARGET_BAND)
DEADBAND_MIN_UE = 1.5     # 死区下限：640Hz 档噪声 rms 0.92 με，死区小于此值会持续抖动
DEADBAND_UE = max(DEADBAND_MIN_UE, TARGET_MN / M_PER_UE * DEADBAND)
DOWN_GAIN = 90.0
UP_GAIN = 45.0
MAX_DOWN = 350
MAX_UP = 200
MIN_SPEED = 60
APPROACH_SPEED = 150
LOOP_MS = 0               # 0 = 不固定等待，全速跑（实测链路可达 200 Hz+）
STATE_EVERY = 10          # 每 N 个控制周期读一次控制器状态（故障/位置）
FILTER_ALPHA = 0.6

# 采样档位（寄存器 14）：1=10Hz 2=40Hz 3=640Hz 4=1280Hz
# 实测：40Hz 档噪声 rms 0.28 με，640Hz 档 0.92 με 且无半更新尖峰，
#       1280Hz 档原始峰峰 121 με（半更新尖峰），三取中值后才能用。
# 640Hz 档在噪声与更新率之间最平衡，作为默认。
GEAR_DEFAULT = 3
GEAR_NAMES = {1: "10Hz", 2: "40Hz", 3: "640Hz", 4: "1280Hz"}

# 接触判据：变化率 + 连续确认（单次会因噪声误判，实测踩过）
CONTACT_SIGN = -1         # 下压 → 应变为负（2026-11-24 手压实测 −1112 με）
CONTACT_RATE = 12.0       # με/s，仅作快速撞上的补充判据
# 空程实测：整条 1.6 mm 空程里应变只在 −0.7 ~ −1.5 με 之间漂，
# 而接触后按 0.34 με/μm 增长，因此用「偏离基线」判接触，比速率可靠。
CONTACT_DEV = 4.0         # με，偏离基线超过此值即认为接触（新口径约 1.3~2.5 mN，视口径）
CONTACT_CONFIRM = 3       # 连续周期数
CONTACT_MIN_STRAIN = 0.8  # με

# 方向（2026-11-24 实测更正）：
#   正位置 = 向下（底端 4236 为机械死限位，再往下顶会报 1007/1044）
#   负位置 = 向上（到 -31558 被负向软限位拦住，与 ARevPLim 完全一致）
# 之前按「断电自由滑向负值」误判为负=向下，导致 1.68 mm 的“下探”其实在上升。
DOWN_SIGN = 1

# ==================== 安全 ====================
ZERO_SAMPLES = 50
MAX_RUNTIME_S = 90.0
POS_MARGIN = 1500
MAX_POS_JUMP = 3000

# ==================== 循环流程（伺服→升顶→下探→测量）====================
LIFT_SPEED = 5000         # counts/s，上升速度（约 0.25 mm/s）
TOP_MARGIN = 2500         # 距正向软限位留的余量，作为「最高处」
TOP_TOL = 50              # 认为已到最高处的容差 counts（太宽会顶进软限位判定）
SETTLE_S = 0.6            # 停稳等待


class Agito:
    """通过常驻 shell 与 AGD200 交互，本进程不建立控制器连接。"""

    def __init__(self, addr=SHELL_ADDR):
        self.addr = addr
        self.sock = None

    def _ensure(self):
        if self.sock is None:
            self.sock = socket.create_connection(self.addr, timeout=10)
            self.sock.settimeout(20)

    def cmd(self, line):
        self._ensure()
        self.sock.sendall((line + "\n").encode("utf-8"))
        buf = b""
        while MARKER not in buf:
            data = self.sock.recv(65536)
            if not data:
                self.sock = None
                raise IOError("shell 连接已断开，请确认 shell --port 9123 仍在运行")
            buf += data
        return buf.split(MARKER)[0].decode("utf-8", "replace")

    def _json(self, text):
        i, j = text.find("{"), text.rfind("}")
        if i < 0 or j <= i:
            return None
        try:
            return json.loads(text[i:j + 1])
        except ValueError:
            return None

    def jog(self, speed):
        return self._json(self.cmd("jograw %d" % speed))

    def stop(self):
        return self.jog(0)

    def api(self, method, *args):
        return self.cmd(" ".join(["api", method] + [str(a) for a in args]))

    def enable(self):
        return self.api("MotorOn")

    def disable(self):
        return self.api("MotorOff")

    def probe(self, *keys):
        d = self._json(self.cmd("probe " + " ".join(keys)))
        if not d:
            return {}
        out = {}
        for k, v in (d.get("probes") or {}).items():
            try:
                out[k] = int(v.get("response"))
            except (TypeError, ValueError):
                out[k] = None
        return out

    def state(self):
        p = self.probe("APos", "AConFlt", "AMotorOn")
        return {"pos": p.get("APos"), "fault": p.get("AConFlt"), "on": p.get("AMotorOn")}

    def limits(self):
        p = self.probe("ARevPLim", "AFwdPLim")
        return p.get("ARevPLim"), p.get("AFwdPLim")

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None


def read_strain(ser, tries=3):
    """读微应变；3 遍取中位数，剔除寄存器半更新造成的尖峰。"""
    vals = []
    for _ in range(tries):
        regs, _ = read_regs(ser, 0, 2, timeout=0.1)
        if regs and len(regs) >= 2:
            vals.append(to_signed32(regs[0], regs[1]) / 10.0)
    if not vals:
        return None
    vals.sort()
    return vals[len(vals) // 2]


def measure_zero(ser):
    vals = []
    t0 = time.time()
    while len(vals) < ZERO_SAMPLES and time.time() - t0 < 3.0:
        v = read_strain(ser)
        if v is not None:
            vals.append(v)
        time.sleep(0.005)
    if not vals:
        return None
    vals.sort()
    n = len(vals)
    med = vals[n // 2]
    p10, p90 = vals[int(n * 0.1)], vals[min(int(n * 0.9), n - 1)]
    spikes = sum(1 for v in vals if abs(v - med) > 20)
    return {"zero": round(med, 2), "n": n,
            "min": round(vals[0], 2), "max": round(vals[-1], 2),
            "pp": round(vals[-1] - vals[0], 2),
            "pp_robust": round(p90 - p10, 2),   # 抗尖峰：10~90 分位跨度
            "spikes": spikes}


REG_GEAR = 14
REG_WP = 23          # 写保护开关：1=解锁，0=锁定（改任何参数前都要先解锁）


def write_reg(ser, reg, value, timeout=0.4):
    """写单个保持寄存器，返回回显是否与请求一致。"""
    p = bytes([1, 0x06, reg >> 8, reg & 0xFF, value >> 8, value & 0xFF])
    c = crc16(p)
    req = p + bytes([c & 0xFF, (c >> 8) & 0xFF])
    ser.reset_input_buffer()
    ser.write(req)
    ser.flush()
    resp = b""
    t0 = time.time()
    while len(resp) < 8 and time.time() - t0 < timeout:
        chunk = ser.read(8 - len(resp))
        if chunk:
            resp += chunk
    return resp[:8] == req


def read_gear(ser):
    """读寄存器 14 的采样档位。"""
    regs, _ = read_regs(ser, REG_GEAR, 1, timeout=0.3)
    return regs[0] if regs else None


def set_gear(ser, gear):
    """写寄存器 14 改采样档位（需先解写保护）并读回校验。返回 (旧档, 新档)。"""
    old = read_gear(ser)
    if old == gear:
        return old, gear
    write_reg(ser, REG_WP, 1)
    time.sleep(0.1)
    ok = write_reg(ser, REG_GEAR, gear)
    time.sleep(0.3)
    write_reg(ser, REG_WP, 0)
    ser.reset_input_buffer()
    new = read_gear(ser)
    time.sleep(0.9)          # 换档后等模块内部重新稳定
    return old, (new if ok else None)


def open_serial(gear, out):
    """打开串口并按 gear 设定采样档位。返回 (ser, 原档位)。"""
    ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    return ser, apply_gear(ser, gear, out)


def apply_gear(ser, gear, out):
    """按 --gear 设置采样档位；返回原档位（用于收尾恢复），0 表示不动。"""
    if not gear:
        g = read_gear(ser)
        out["gear"] = {"now": g, "name": GEAR_NAMES.get(g), "changed": False}
        return None
    old, new = set_gear(ser, gear)
    out["gear"] = {"before": old, "now": new, "name": GEAR_NAMES.get(new),
                   "changed": old != new}
    print("采样档位 %s（原 %s）" % (GEAR_NAMES.get(new, new), GEAR_NAMES.get(old, old)),
          flush=True)
    return old


def restore_gear(ser, old):
    if old:
        try:
            if read_gear(ser) != old:
                set_gear(ser, old)
        except Exception:
            pass


def configure_force(target_mn=None, m_per_ue=None):
    """按目标力与换算口径重算目标带（μɛ）。

    力值一律由「目标力 ÷ 每με对应力」得到，避免代码里出现两套口径。
    返回实际生效的配置，供打印。
    """
    global M_PER_UE, TARGET_MN, TARGET_MIN, TARGET_MAX, DEADBAND_UE
    if m_per_ue is not None:
        if m_per_ue <= 0:
            raise SystemExit("--m-per-ue 必须为正数")
        M_PER_UE = float(m_per_ue)
    if target_mn is not None:
        if target_mn <= 0:
            raise SystemExit("--target-mn 必须为正数")
        TARGET_MN = float(target_mn)
    center = TARGET_MN / M_PER_UE
    TARGET_MIN = center * (1 - TARGET_BAND)
    TARGET_MAX = center * (1 + TARGET_BAND)
    DEADBAND_UE = max(DEADBAND_MIN_UE, center * DEADBAND)
    return {"target_mN": TARGET_MN, "m_per_ue": M_PER_UE,
            "center_ue": round(center, 2),
            "band_ue": [round(TARGET_MIN, 2), round(TARGET_MAX, 2)],
            "deadband_ue": round(DEADBAND_UE, 2),
            "force_band_mN": [round(TARGET_MIN * M_PER_UE, 2),
                              round(TARGET_MAX * M_PER_UE, 2)]}


def clamp_speed(mag, min_abs, max_abs):
    v = int(round(mag))
    if v <= 0:
        return 0
    return max(min_abs, min(v, max_abs))


def precheck(ag):
    """连接、限位、故障、使能。返回 (ok, info)。"""
    st = ag.state()
    if not st or st.get("pos") is None:
        return False, {"error": "读不到控制器状态（shell 是否在运行？）"}
    rev, fwd = ag.limits()
    info = {"state": st, "limits": [rev, fwd]}
    if st["fault"] != 0:
        # 手册：ConFlt 在下次电机使能时被清除。1007/1044/1046 都是保护类，
        # 实测使能一次即可清掉；若清不掉说明是真故障，直接停。
        ag.enable()
        time.sleep(0.6)
        st2 = ag.state() or {}
        info["fault_cleared"] = {"before": st["fault"], "after": st2.get("fault"),
                                 "on": st2.get("on")}
        if st2.get("fault") != 0:
            return False, dict(info, error="故障码 %s 清不掉，需人工检查"
                               % st2.get("fault"))
        st = st2
    if st["on"] != 1:
        ag.enable()
        time.sleep(0.4)
        st = ag.state()
        info["after_enable"] = st
        if not st or st.get("fault") != 0 or st.get("on") != 1:
            return False, dict(info, error="使能失败：%s" % st)
    return True, info


def cmd_approach(args):
    """匀速下探，实时打印，连续确认接触即停。默认保持使能。"""
    out = {"mode": "approach", "ok": False}
    ser, gear_old = open_serial(args.gear, out)
    ag = Agito()
    try:
        z = measure_zero(ser)
        out["zero"] = z
        if z is None:
            out["error"] = "读不到应变，检查 CMCU-06A 是否被占用"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        zero = z["zero"]

        ok, info = precheck(ag)
        out.update(info)
        if not ok:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        p0 = ag.state()["pos"]
        print("已使能并锁轴，起始位置 %d，以 %d counts/s 下探，最长 %g s"
              % (p0, args.speed, args.seconds), flush=True)

        filt = None
        last_filt = last_t = None
        contact_count = 0
        t0 = time.time()
        last_print = 0.0
        contacted = False
        abort = None

        try:
            while True:
                now = time.time()
                elapsed = now - t0
                if elapsed > args.seconds:
                    abort = "未检测到接触，已下探 %.1f s" % elapsed
                    break

                raw = read_strain(ser)
                st = ag.state()
                if not st or st.get("pos") is None:
                    abort = "读状态失败"
                    break
                if st["fault"] != 0:
                    abort = "故障码 %s" % st["fault"]
                    break
                if raw is None:
                    time.sleep(LOOP_MS / 1000.0)
                    continue

                strain = raw - zero
                filt = strain if filt is None else FILTER_ALPHA * strain + (1 - FILTER_ALPHA) * filt
                rate = 0.0
                if last_t is not None and last_filt is not None:
                    dt = now - last_t
                    if dt > 1e-6:
                        rate = (filt - last_filt) / dt
                last_filt, last_t = filt, now

                if elapsed - last_print > 0.5:
                    print("  t=%5.2f s  pos=%7d  raw=%8.2f  filt=%7.2f  rate=%7.1f"
                          % (elapsed, st["pos"], raw, filt, rate), flush=True)
                    last_print = elapsed

                dev = filt * CONTACT_SIGN
                pressed = dev > CONTACT_DEV or (dev > CONTACT_MIN_STRAIN
                                                and (rate * CONTACT_SIGN) > CONTACT_RATE)
                contact_count = contact_count + 1 if pressed else 0
                if contact_count >= CONTACT_CONFIRM:
                    ag.stop()
                    contacted = True
                    out["contact"] = {"t": round(elapsed, 3), "pos": st["pos"],
                                      "strain": round(filt, 2), "rate_ue_s": round(rate, 1),
                                      "travel": st["pos"] - p0}
                    print("★★ 接触：t=%.2f s  pos=%d  strain=%.2f  rate=%.1f 行程 %d counts (%.1f μm)"
                          % (elapsed, st["pos"], filt, rate, st["pos"] - p0,
                             abs(st["pos"] - p0) * 0.05), flush=True)
                    break

                ag.jog(args.speed)
                time.sleep(LOOP_MS / 1000.0)
        except KeyboardInterrupt:
            abort = "用户中断"

        ag.stop()
        time.sleep(0.2)
        out["final"] = ag.state()
        out["contacted"] = contacted
        out["aborted"] = abort
        out["ok"] = True
        if args.release:
            ag.disable()
            out["released"] = True
        else:
            out["released"] = False
            print("电机保持使能（shell 常驻，轴不会滑走）。要松开加 --release。", flush=True)
    finally:
        ag.close()
        restore_gear(ser, gear_old)
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args):
    """闭环：寻接触 -> 跟踪。"""
    out = {"mode": "run", "ok": False, "events": [], "samples": 0}
    ser, gear_old = open_serial(args.gear, out)
    ag = Agito()
    log_dir = os.path.join(_HERE, "data")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "force_run_%s.csv" % time.strftime("%Y%m%d_%H%M%S"))
    f = open(log_path, "w", newline="", encoding="utf-8-sig")
    writer = csv.writer(f)
    try:
        z = measure_zero(ser)
        out["zero"] = z
        if z is None:
            out["error"] = "读不到应变"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        zero = z["zero"]

        ok, info = precheck(ag)
        out.update(info)
        if not ok:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        rev, fwd = ag.limits()
        writer.writerow(["t_s", "phase", "strain_raw", "strain_filt", "pos", "speed_cmd", "fault"])

        phase = "seeking"
        filt = None
        last_filt = last_t = None
        st = None
        last_pos = ag.state()["pos"]
        contact_count = 0
        t0 = time.time()
        max_runtime = args.seconds if args.seconds > 0 else MAX_RUNTIME_S
        n = 0
        abort = None

        try:
            while True:
                now = time.time()
                elapsed = now - t0
                if elapsed > max_runtime:
                    abort = "超时 %.0f s" % max_runtime
                    break

                raw = read_strain(ser)
                if n % STATE_EVERY == 0 or st is None:
                    st = ag.state()
                    if not st or st.get("pos") is None:
                        abort = "读状态失败"
                        break
                    if st["fault"] != 0:
                        abort = "故障码 %s" % st["fault"]
                        break
                    if abs(st["pos"] - last_pos) > MAX_POS_JUMP:
                        abort = "位置跳变 %d -> %d" % (last_pos, st["pos"])
                        break
                    last_pos = st["pos"]
                    if rev is not None and fwd is not None and not (rev + POS_MARGIN < st["pos"] < fwd - POS_MARGIN):
                        abort = "接近软限位：pos=%d 不在 [%d,%d]" % (st["pos"], rev + POS_MARGIN, fwd - POS_MARGIN)
                        break
                if raw is None:
                    continue

                strain = raw - zero
                filt = strain if filt is None else FILTER_ALPHA * strain + (1 - FILTER_ALPHA) * filt
                rate = 0.0
                if last_t is not None and last_filt is not None:
                    dt = now - last_t
                    if dt > 1e-6:
                        rate = (filt - last_filt) / dt
                last_filt, last_t = filt, now

                speed = 0
                if phase == "seeking":
                    dev = filt * CONTACT_SIGN
                    pressed = dev > CONTACT_DEV or (dev > CONTACT_MIN_STRAIN
                                                    and (rate * CONTACT_SIGN) > CONTACT_RATE)
                    contact_count = contact_count + 1 if pressed else 0
                    if contact_count >= CONTACT_CONFIRM:
                        phase = "tracking"
                        out["events"].append({"t": round(elapsed, 3), "event": "接触建立",
                                              "strain": round(filt, 2), "rate": round(rate, 1),
                                              "pos": st["pos"]})
                        speed = 0
                    else:
                        speed = APPROACH_SPEED * DOWN_SIGN
                else:
                    press = filt * CONTACT_SIGN          # 压入量，正=已受力
                    if press < TARGET_MIN - DEADBAND_UE:
                        speed = clamp_speed((TARGET_MIN - DEADBAND_UE - press) * DOWN_GAIN,
                                            MIN_SPEED, MAX_DOWN) * (-CONTACT_SIGN)
                    elif press > TARGET_MAX + DEADBAND_UE:
                        speed = -clamp_speed((press - TARGET_MAX - DEADBAND_UE) * UP_GAIN,
                                             MIN_SPEED, MAX_UP) * (-CONTACT_SIGN)
                    else:
                        speed = 0

                if args.dry:
                    pass
                elif speed == 0:
                    ag.stop()
                else:
                    ag.jog(speed)

                writer.writerow([round(elapsed, 4), phase, round(raw, 2), round(filt, 2),
                                 st["pos"], speed, st["fault"]])
                n += 1
                time.sleep(LOOP_MS / 1000.0)
        except KeyboardInterrupt:
            abort = "用户中断"

        ag.stop()
        time.sleep(0.2)
        out["final"] = ag.state()
        out["samples"] = n
        out["hz"] = round(n / max(elapsed, 1e-6), 1)
        out["aborted"] = abort
        out["log"] = log_path
        out["ok"] = abort is None
        if getattr(args, "release", False):
            ag.disable()
            out["released"] = True
            print("已禁能释放（轴会因无抱闸滑走）", flush=True)
        else:
            out["released"] = False
            print("保持使能，轴锁在原地（要松开加 --release）", flush=True)
    finally:
        f.close()
        ag.close()
        restore_gear(ser, gear_old)
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def move_to(ag, target, speed=LIFT_SPEED, timeout=120.0, label="定位"):
    """双向移动到 target（位置增大=向上），带堵转检测。返回 (到位位置, 错误)。"""
    t0 = time.time()
    last_print = 0.0
    still = 0
    prev = None
    while time.time() - t0 < timeout:
        st = ag.state()
        if not st or st.get("pos") is None:
            ag.stop()
            return None, "读状态失败"
        if st["fault"] != 0:
            ag.stop()
            return None, "故障码 %s" % st["fault"]
        pos = st["pos"]
        if abs(pos - target) <= TOP_TOL:
            ag.stop()
            time.sleep(SETTLE_S)
            return (ag.state() or {}).get("pos"), None
        gap = abs(target - pos)
        spd = int(max(300, min(speed, gap * 4)))
        ag.jog(spd if pos < target else -spd)
        if prev is not None:
            still = still + 1 if abs(pos - prev) < 8 else 0
            if still >= 3:
                ag.stop()
                return None, "%s时位置不动（堵转）pos=%d 目标 %d" % (label, pos, target)
        prev = pos
        el = time.time() - t0
        if el - last_print > 1.0:
            print("     %s pos=%7d → %d  (%.0f s)" % (label, pos, target, el), flush=True)
            last_print = el
        time.sleep(0.05)
    ag.stop()
    return None, "%s超时 %.0f s" % (label, timeout)


def lift_to_top(ag, top, speed=LIFT_SPEED, timeout=120.0):
    """升到最高处（兼容旧调用）。"""
    return move_to(ag, top, speed=speed, timeout=timeout, label="上升")


def descend_until_contact(ag, ser, zero, speed, max_seconds, rev):
    """匀速下探，连续确认接触即停。返回 (接触信息, 错误)。"""
    filt = last_filt = last_t = None
    contact_count = 0
    t0 = time.time()
    st0 = ag.state() or {}
    p0 = st0.get("pos")
    last_print = 0.0
    prev_pos = None
    still = 0
    st = st0
    i = 0
    while True:
        now = time.time()
        elapsed = now - t0
        if elapsed > max_seconds:
            ag.stop()
            return None, "下探 %.0f s 未接触（pos=%s）" % (elapsed, (ag.state() or {}).get("pos"))
        raw = read_strain(ser)
        # 状态读取降频：每 STATE_EVERY 个周期读一次，其余复用上一次的值
        if i % STATE_EVERY == 0 or st is None:
            st = ag.state()
            if not st or st.get("pos") is None:
                ag.stop()
                return None, "读状态失败"
            if st["fault"] != 0:
                ag.stop()
                return None, "故障码 %s" % st["fault"]
            if rev is not None and st["pos"] < rev + POS_MARGIN:
                ag.stop()
                return None, "触及负向安全边界 pos=%d（下限 %d）" % (st["pos"], rev + POS_MARGIN)
            if prev_pos is not None:
                still = still + 1 if abs(st["pos"] - prev_pos) < 4 else 0
                if still >= 3:
                    ag.stop()
                    return None, "下探时位置不动（机械下限）pos=%d" % st["pos"]
            prev_pos = st["pos"]
        i += 1
        if raw is None:
            continue

        strain = raw - zero
        filt = strain if filt is None else FILTER_ALPHA * strain + (1 - FILTER_ALPHA) * filt
        rate = 0.0
        if last_t is not None and last_filt is not None:
            dt = now - last_t
            if dt > 1e-6:
                rate = (filt - last_filt) / dt
        last_filt, last_t = filt, now

        if elapsed - last_print > 0.5:
            print("     下探 pos=%7d  filt=%7.2f  rate=%7.1f" % (st["pos"], filt, rate), flush=True)
            last_print = elapsed

        dev = filt * CONTACT_SIGN
        pressed = dev > CONTACT_DEV or (dev > CONTACT_MIN_STRAIN
                                        and (rate * CONTACT_SIGN) > CONTACT_RATE)
        contact_count = contact_count + 1 if pressed else 0
        if contact_count >= CONTACT_CONFIRM:
            ag.stop()
            time.sleep(0.15)
            return {"pos": st["pos"], "strain_ue": round(filt, 2), "rate_ue_s": round(rate, 1),
                    "travel": (st["pos"] - p0) if p0 is not None else None,
                    "t_s": round(elapsed, 2)}, None

        ag.jog(speed)
        time.sleep(LOOP_MS / 1000.0)


def measure_hold(ag, ser, zero, seconds):
    """在当前位置保持不动，采样 strain 若干秒。"""
    vals = []
    t0 = time.time()
    fault = None
    while time.time() - t0 < seconds:
        raw = read_strain(ser)
        if raw is not None:
            vals.append(raw - zero)
        st = ag.state()
        if st and st.get("fault") not in (0, None):
            fault = st.get("fault")
            break
        time.sleep(0.005)
    if fault is not None:
        return {"error": "测量中故障码 %s" % fault}
    if not vals:
        return {"error": "测量无数据"}
    vals.sort()
    mean = sum(vals) / len(vals)
    return {"n": len(vals), "mean_ue": round(mean, 2), "min_ue": round(vals[0], 2),
            "max_ue": round(vals[-1], 2), "pp_ue": round(vals[-1] - vals[0], 2),
            "force_mN": round(mean * M_PER_UE, 3)}


def cmd_cycle(args):
    """伺服 → 升到最高处 → 下探找接触 → 测量，可重复。"""
    out = {"mode": "cycle", "ok": False, "runs": []}
    ser, gear_old = open_serial(args.gear, out)
    ag = Agito()
    log_dir = os.path.join(_HERE, "data")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "cycle_%s.csv" % time.strftime("%Y%m%d_%H%M%S"))
    f = open(log_path, "w", newline="", encoding="utf-8-sig")
    writer = csv.writer(f)
    writer.writerow(["cycle", "pos_top", "zero_ue", "pos_contact", "travel_counts",
                     "contact_strain_ue", "rate_ue_s", "mean_ue", "min_ue", "max_ue",
                     "pp_ue", "force_mN", "error"])
    try:
        ok, info = precheck(ag)
        out.update(info)
        if not ok:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        rev, fwd = ag.limits()
        if args.top is not None:
            top = args.top
        else:
            top = None
            if os.path.exists(TOP_FILE):
                try:
                    with open(TOP_FILE, encoding="utf-8") as fh:
                        top = int(json.load(fh)["top"])
                except Exception:
                    top = None
            if top is None:
                out["error"] = "缺 top.json（真实机械上限），先跑 find-top"
                print(json.dumps(out, ensure_ascii=False, indent=2))
                return 1
        top = min(top, fwd - POS_MARGIN)
        if rev is not None and top <= rev + POS_MARGIN:
            print(json.dumps({"ok": False, "error": "最高处 %d 不在安全区" % top},
                             ensure_ascii=False, indent=2))
            return 1
        out["top"] = top
        print("软限位 [%d, %d]，最高处 %d，下探 %d counts/s，共 %d 次"
              % (rev, fwd, top, args.speed, args.cycles), flush=True)

        for i in range(1, args.cycles + 1):
            print("\n===== 第 %d/%d 次 =====" % (i, args.cycles), flush=True)
            rec = {"cycle": i}

            # 1) 伺服
            ag.api("GoToPosMode")
            time.sleep(0.2)
            st = ag.state() or {}
            if st.get("on") != 1:
                ag.enable()
                time.sleep(0.4)
            st = ag.state() or {}
            if st.get("fault") != 0 or st.get("on") != 1:
                rec["error"] = "伺服失败 %s" % st
                out["runs"].append(rec)
                break
            rec["servo"] = st

            # 2) 升到最高处
            print("  [1/3] 升到最高处 ...", flush=True)
            pos_top, err = lift_to_top(ag, top)
            rec["pos_top"] = pos_top
            if err:
                rec["error"] = err
                out["runs"].append(rec)
                writer.writerow([i, pos_top, "", "", "", "", "", "", "", "", "", "", err])
                break
            print("     到位 pos=%d" % pos_top, flush=True)

            # 最高处取零点（此时未接触，是最干净的基准）
            z = measure_zero(ser)
            if z is None:
                rec["error"] = "读不到应变"
                out["runs"].append(rec)
                break
            zero = z["zero"]
            rec["zero_ue"] = zero
            print("     零点 %.2f με（峰峰 %.2f）" % (zero, z["max"] - z["min"]), flush=True)

            # 3) 下探
            print("  [2/3] 下探 ...", flush=True)
            contact, err = descend_until_contact(ag, ser, zero, args.speed,
                                                 args.seconds, rev)
            if err:
                rec["error"] = err
                out["runs"].append(rec)
                writer.writerow([i, pos_top, zero, "", "", "", "", "", "", "", "", "", err])
                print("     %s" % err, flush=True)
            else:
                rec["contact"] = contact
                print("     ★接触 pos=%d  应变=%.2f με  行程 %s counts"
                      % (contact["pos"], contact["strain_ue"], contact["travel"]), flush=True)

                # 4) 测量
                print("  [3/3] 测量 %.1f s ..." % args.measure, flush=True)
                m = measure_hold(ag, ser, zero, args.measure)
                rec["measure"] = m
                if "error" in m:
                    print("     %s" % m["error"], flush=True)
                else:
                    print("     均值 %.2f με = %.3f mN   峰峰 %.2f με   n=%d"
                          % (m["mean_ue"], m["force_mN"], m["pp_ue"], m["n"]), flush=True)
                writer.writerow([i, pos_top, zero, contact["pos"], contact["travel"],
                                 contact["strain_ue"], contact["rate_ue_s"],
                                 m.get("mean_ue", ""), m.get("min_ue", ""), m.get("max_ue", ""),
                                 m.get("pp_ue", ""), m.get("force_mN", ""), m.get("error", "")])
                out["runs"].append(rec)

        # 收尾：默认回最高处并保持使能（不把测头压在工件上）
        if not args.stay:
            print("\n回最高处 ...", flush=True)
            lift_to_top(ag, top)
        out["final"] = ag.state()
        out["log"] = log_path
        out["ok"] = all("error" not in r for r in out["runs"]) and bool(out["runs"])
    finally:
        f.close()
        ag.close()
        restore_gear(ser, gear_old)
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


TOP_FILE = os.path.join(_HERE, "data", "top.json")


def cmd_goto(args):
    """把轴移到指定位置（自动使能、双向、带堵转保护）。"""
    out = {"mode": "goto", "ok": False, "target": args.position}
    ag = Agito()
    try:
        ok, info = precheck(ag)
        out.update(info)
        if not ok:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        print("从 %s 移到 %d（%d counts/s）"
              % ((ag.state() or {}).get("pos"), args.position, args.speed), flush=True)
        pos, err = move_to(ag, args.position, speed=args.speed, timeout=args.timeout,
                           label="定位")
        out["pos"] = pos
        out["error"] = err
        out["final"] = ag.state()
        out["ok"] = err is None
        print("到位 pos=%s  %s" % (pos, err or ""), flush=True)
    finally:
        ag.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


def cmd_check(args):
    """开工前自检：只读，不动电机。"""
    out = {"mode": "check", "ok": False}
    issues = []

    try:
        ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.3)
    except Exception as exc:
        out["serial"] = {"ok": False, "error": str(exc)}
        issues.append("串口 %s 打不开：%s（CMCU 调试软件是否还开着？）" % (COM_PORT, exc))
        ser = None

    if ser is not None:
        g = read_gear(ser)
        out["serial"] = {"ok": True, "port": COM_PORT, "gear": g,
                         "gear_name": GEAR_NAMES.get(g)}
        z = measure_zero(ser)
        out["strain"] = z
        if z is None:
            issues.append("读不到应变数据")
        else:
            out["strain_pp_robust_ue"] = z["pp_robust"]
            out["strain_spikes"] = z["spikes"]
            if z["pp_robust"] > 20:
                issues.append("静态峰峰 %.1f με 偏大（应 <20）" % z["pp_robust"])
            if z["spikes"]:
                print("  注意：%d/%d 个采样是半更新尖峰（原始峰峰 %.1f με），"
                      "三取中值已剔除，建议用 --gear 3" % (z["spikes"], z["n"], z["pp"]))
        ser.close()

    ag = Agito()
    try:
        st = ag.state()
        rev, fwd = ag.limits()
        out["controller"] = {"state": st, "limits": [rev, fwd]}
        if not st or st.get("pos") is None:
            issues.append("常驻会话不可达：先启动 agito_bridge.py shell --port 9123")
        else:
            if st.get("fault"):
                issues.append("控制器有故障码 %s（run/cycle 会自动尝试清除）" % st["fault"])
            if st.get("on") != 1:
                issues.append("电机当前未使能（run/cycle 会自动使能）")
            if rev is not None and fwd is not None and not (rev < st["pos"] < fwd):
                issues.append("当前位置 %s 超出软限位 [%s, %s]" % (st["pos"], rev, fwd))
    except Exception as exc:
        issues.append("常驻会话不可达：%s（先启动 agito_bridge.py shell --port 9123）"
                      % type(exc).__name__)
        out["controller"] = {"ok": False, "error": str(exc)}
    finally:
        ag.close()

    out["issues"] = issues
    out["ok"] = not issues
    print("自检结果：%s" % ("通过，可以开工" if out["ok"] else "发现 %d 项问题" % len(issues)))
    for s in issues:
        print("  ! %s" % s)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


def cmd_find_top(args):
    """低速向上摸机械上限，存 top.json，然后退回安全高度。"""
    out = {"mode": "find_top", "ok": False}
    ag = Agito()
    try:
        ok, info = precheck(ag)
        out.update(info)
        if not ok:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        rev, fwd = ag.limits()
        st = ag.state() or {}
        start = st.get("pos")
        print("起点 pos=%d，以 %d counts/s 向上摸限（软限位写作 %s，可能不实）"
              % (start, args.speed, fwd), flush=True)

        prev = start
        still = 0
        stop_pos = None
        t0 = time.time()
        ag.jog(args.speed)
        while time.time() - t0 < args.seconds:
            time.sleep(0.05)
            st = ag.state()
            if not st or st.get("pos") is None:
                ag.stop()
                out["error"] = "读状态失败"
                break
            if st["fault"] != 0:
                ag.stop()
                out["error"] = "故障码 %s（摸到硬限位）" % st["fault"]
                stop_pos = prev
                break
            pos = st["pos"]
            d = pos - prev
            prev = pos
            still = still + 1 if d < 8 else 0
            if still >= 2:
                ag.stop()
                stop_pos = pos
                break
            if fwd is not None and pos > fwd - POS_MARGIN:
                ag.stop()
                out["error"] = "到达软限位"
                break
        else:
            ag.stop()
            out["error"] = "%.0f s 内未摸到上限" % args.seconds

        out["stop_pos"] = stop_pos
        out["start"] = start
        if stop_pos is None:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1

        top = stop_pos - args.backoff
        os.makedirs(os.path.dirname(TOP_FILE), exist_ok=True)
        with open(TOP_FILE, "w", encoding="utf-8") as f:
            json.dump({"top": top, "stop_pos": stop_pos, "backoff": args.backoff,
                       "at": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
        out["top"] = top
        print("机械上限 pos=%d（行程 %d counts = %.1f μm），取最高处 %d，退到该处"
              % (stop_pos, stop_pos - start, (stop_pos - start) * 0.05, top), flush=True)
        pos_top, err = lift_to_top(ag, top, speed=args.speed)
        out["pos_top"] = pos_top
        out["lift_error"] = err
        out["final"] = ag.state()
        out["ok"] = err is None
    finally:
        ag.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


def main():
    p = argparse.ArgumentParser(description="位置模式力闭环（经常驻 shell 访问控制器）")
    sub = p.add_subparsers(dest="cmd")

    def add_gear(p):
        p.add_argument("--gear", type=int, default=GEAR_DEFAULT, choices=[0, 1, 2, 3, 4],
                       help="采样档位 1=10Hz 2=40Hz 3=640Hz 4=1280Hz，0=不改（默认 %d）"
                            % GEAR_DEFAULT)

    def add_force(p):
        p.add_argument("--target-mn", type=float, default=None,
                       help="目标接触力 mN（默认 %g）。目标带按 ±%d%% 自动换算成 με"
                            % (TARGET_MN, int(TARGET_BAND * 100)))
        p.add_argument("--m-per-ue", type=float, default=None,
                       help="力↔应变口径 mN/με（默认 %.3f = 新仿真单片口径；"
                            "砝码标定后填实测值）" % M_PER_UE)

    ap = sub.add_parser("approach", help="使能后匀速下探找接触")
    ap.add_argument("--speed", type=int, default=150, help="下探速度 counts/s，正=向下")
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--release", action="store_true", help="结束后禁能（默认保持使能）")
    add_gear(ap)
    add_force(ap)
    ap.set_defaults(func=cmd_approach)

    rn = sub.add_parser("run", help="闭环：寻接触→跟踪到目标力")
    rn.add_argument("--dry", action="store_true", help="只走逻辑不真正 Jog")
    rn.add_argument("--seconds", type=float, default=0)
    rn.add_argument("--release", action="store_true",
                    help="结束后禁能（默认保持使能，避免轴滑走）")
    add_gear(rn)
    add_force(rn)
    rn.set_defaults(func=cmd_run)

    cy = sub.add_parser("cycle", help="伺服→升到最高处→下探→测量，可重复")
    cy.add_argument("--cycles", type=int, default=1, help="循环次数")
    cy.add_argument("--top", type=int, default=None,
                    help="最高处位置，默认读 data/top.json")
    cy.add_argument("--speed", type=int, default=600,
                    help="下探速度 counts/s，正=向下（默认 +600 = 30 μm/s）")
    cy.add_argument("--seconds", type=float, default=150.0, help="单次下探最长时间 s")
    cy.add_argument("--measure", type=float, default=5.0, help="接触后测量时长 s")
    cy.add_argument("--stay", action="store_true",
                    help="结束后停在接触点（默认回最高处）")
    add_gear(cy)
    add_force(cy)
    cy.set_defaults(func=cmd_cycle)

    ck = sub.add_parser("check", help="开工前自检：会话/串口/控制器/档位/基线")
    add_force(ck)
    ck.set_defaults(func=cmd_check)

    gt = sub.add_parser("goto", help="移到指定位置（双向，带堵转保护）")
    gt.add_argument("position", type=int, help="目标位置 counts")
    gt.add_argument("--speed", type=int, default=2000, help="移动速度 counts/s（默认 2000）")
    gt.add_argument("--timeout", type=float, default=120.0)
    gt.set_defaults(func=cmd_goto)

    ft = sub.add_parser("find-top", help="低速向上摸机械上限并存档")
    ft.add_argument("--speed", type=int, default=400, help="上探速度 counts/s")
    ft.add_argument("--seconds", type=float, default=30.0)
    ft.add_argument("--backoff", type=int, default=200, help="从机械上限退让的 counts")
    ft.set_defaults(func=cmd_find_top)

    args = p.parse_args()
    if not hasattr(args, "func"):
        p.print_help()
        return 2
    cfg = configure_force(getattr(args, "target_mn", None),
                          getattr(args, "m_per_ue", None))
    if args.func.__name__ in ("cmd_run", "cmd_cycle", "cmd_check", "cmd_approach"):
        tag = ("未标定，按新仿真单片口径估算" if abs(cfg["m_per_ue"] - DEFAULT_M_PER_UE) < 1e-9
               else "已指定口径")
        print("[力口径] 目标 %.2f mN ÷ %.3f mN/με = %.2f με"
              " → 目标带 %.1f~%.1f με（%.2f~%.2f mN），死区 ±%.1f με  [%s]"
              % (cfg["target_mN"], cfg["m_per_ue"], cfg["center_ue"],
                 cfg["band_ue"][0], cfg["band_ue"][1],
                 cfg["force_band_mN"][0], cfg["force_band_mN"][1],
                 cfg["deadband_ue"], tag), flush=True)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
