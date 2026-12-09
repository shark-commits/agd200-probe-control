# -*- coding: utf-8 -*-
"""影子模式状态门控实机采集（方案 A：自动事件标记）。

不修改 probe_record.py，不运行 V5，补偿值不进入任何控制反馈。
输出两个文件，共用同一 t_s 时基：
  <name>_<ts>.csv         原始采集（字段与 probe_record 一致）
  <name>_<ts>_events.csv  阶段事件日志（时刻、状态、依据）

阶段：
  CLEAR_INIT  悬空初始化 5 s
  CLEAR_TRACK 悬空跟踪 5 s
  APPROACH    低速下探，下行前标记冻结
  CONTACT     原始 input_mv 连续超阈值判定接触，停轴，保持若干秒
  SEPARATION  保持冻结，低速回撤到起点
  CLEAR_RECOV 回到起点停稳后恢复，观察 30~60 s

接触判定只用 AGD200 原始 AAInPort[1]，与 Python 补偿器无关：
  相对悬空基线 drop_raw = baseline - input，连续 N 帧 > 阈值即判接触。
"""
import argparse
import csv
import os
import time
from datetime import datetime

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from agd_link import Link

DATA_DIR = r"C:\Users\贾毅然\Desktop\毕业设计\AGD200采集数据"
FIELDS = ("t_s", "pos", "posref", "cmdpos", "velref", "poserr", "input_mv",
          "zero_mv", "drop_mv", "state", "step", "stable", "loops", "err",
          "phase")


def num(text):
    s = str(text).strip()
    if "ERR" in s.upper():
        raise ValueError("控制器应答错误 %s" % s)
    for tok in reversed(s.replace(",", " ").split()):
        try:
            return int(float(tok))
        except ValueError:
            continue
    raise ValueError("无法解析: %r" % text)


def read_all(L):
    return {
        "pos": num(L.rd("APos")),
        "posref": num(L.rd("AGenData[17]")),
        "cmdpos": num(L.rd("AGenData[11]")),
        "velref": num(L.rd("AGenData[19]")),
        "poserr": num(L.rd("AGenData[18]")),
        "input_mv": num(L.rd("AAInPort[1]")),
        "zero_mv": num(L.rd("AGenData[2]")),
        "drop_mv": num(L.rd("AGenData[9]")),
        "state": num(L.rd("AGenData[8]")),
        "step": num(L.rd("AGenData[30]")),
        "stable": num(L.rd("AGenData[28]")),
        "loops": num(L.rd("AGenData[10]")),
        "err": num(L.rd("AProgError[1]")),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--clear-init", type=float, default=5.0)
    ap.add_argument("--clear-track", type=float, default=5.0)
    ap.add_argument("--contact-thresh", type=int, default=20,
                    help="原始 input 相对前 5 帧中位数的短时下降阈值 mV")
    ap.add_argument("--contact-confirm", type=int, default=4)
    ap.add_argument("--hold", type=float, default=5.0)
    ap.add_argument("--recovery", type=float, default=40.0)
    ap.add_argument("--speed", type=int, default=200)
    ap.add_argument("--travel", type=int, default=10000)
    ap.add_argument("--down-limit", type=int, default=-8000)
    ap.add_argument("--timeout", type=float, default=200.0)
    ap.add_argument("--interval", type=float, default=0.1)
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = os.path.join(DATA_DIR, "%s_%s" % (args.name, stamp))
    csv_path = base + ".csv"
    evt_path = base + "_events.csv"

    rows, events = [], []
    t0 = None
    phase = "CLEAR_INIT"

    def mark(state, note):
        t = time.time() - t0 if t0 is not None else 0.0
        events.append({"t_s": round(t, 3), "state": state, "note": note})
        print("  [%.2fs] %s - %s" % (t, state, note))

    with Link() as L:
        start = num(L.rd("APos"))
        # 安全前置：目标不得越过 downlimit
        if start + args.travel > args.down_limit:
            raise RuntimeError("下探目标越过 downlimit，拒绝启动")
        mark("CLEAR_INIT", "起点 %d counts，悬空停稳" % start)

        t0 = time.time()
        baseline_buf = []
        approach_buf = []
        phase_end = args.clear_init
        confirm = 0
        contact_t = None
        hold_end = None
        approach_started = False
        separating = False
        last = t0

        while True:
            now = time.time()
            t = now - t0
            d = read_all(L)
            d["t_s"] = round(t, 3)
            d["phase"] = phase
            rows.append(d)

            if d["err"] != 0:
                mark("FAULT", "错误码 %d，停机" % d["err"])
                L.wr("AAbsTrgt=%d" % num(L.rd("APosRef")))
                break

            # CLEAR_INIT: 采基线
            if phase == "CLEAR_INIT":
                baseline_buf.append(d["input_mv"])
                if t >= args.clear_init:
                    mark("CLEAR_TRACK", "悬空基线中位数 %d mV" %
                         int(sorted(baseline_buf)[len(baseline_buf)//2]))
                    phase = "CLEAR_TRACK"
                    phase_end = t + args.clear_track

            # CLEAR_TRACK: 稳态跟踪窗口
            elif phase == "CLEAR_TRACK" and t >= phase_end:
                baseline = sorted(baseline_buf)[len(baseline_buf)//2]
                mark("APPROACH", "下行前冻结；基线 %d mV，低速 %d counts/s" %
                     (baseline, args.speed))
                # 下行前标记，然后才写目标
                L.wr("APTPKeepMoving=1")
                L.wr("ASpeed=%d" % args.speed)
                L.wr("AAbsTrgt=%d" % (start + args.travel))
                L.wr("ABegin")
                approach_started = True
                approach_buf = []
                phase = "APPROACH"

            # APPROACH: 用原始 input 的短时下降判接触。
            # 零漂约 0.6 mV/s，即每 0.1 s 采样仅 0.06 mV；接触瞬降数十 mV。
            # 与滑动窗口前值比较，避免固定基线被零漂抬高造成误判。
            elif phase == "APPROACH":
                if len(approach_buf) >= 5:
                    ref = sorted(approach_buf[-6:-1])[2]   # 前 5 帧中位数
                    drop_step = ref - d["input_mv"]        # 正值表示 input 下降
                    if drop_step > args.contact_thresh:
                        confirm += 1
                    else:
                        confirm = 0
                    if confirm >= args.contact_confirm:
                        cur = num(L.rd("APosRef"))
                        L.wr("AAbsTrgt=%d" % cur)   # 撤目标，停在当前位置
                        contact_t = t
                        mark("CONTACT", "原始输入短时下降判接触：Δ=%d mV 连续 %d 帧，pos=%d" %
                             (drop_step, confirm, d["pos"]))
                        phase = "CONTACT"
                        hold_end = t + args.hold
                approach_buf.append(d["input_mv"])

            # CONTACT: 保持，不动作
            elif phase == "CONTACT" and t >= hold_end:
                mark("SEPARATION_CONFIRM", "回撤开始，零点继续冻结")
                L.wr("ASpeed=%d" % args.speed)
                L.wr("AAbsTrgt=%d" % start)
                L.wr("ABegin")
                separating = True
                phase = "SEPARATION_CONFIRM"

            # SEPARATION_CONFIRM: 回到起点附近且停稳
            elif phase == "SEPARATION_CONFIRM":
                if abs(d["pos"] - start) <= 20 and abs(d["velref"]) == 0:
                    mark("CLEAR_RECOV", "回到起点 %d，确认悬空，恢复跟踪" % d["pos"])
                    phase = "CLEAR_RECOV"
                    phase_end = t + args.recovery

            # CLEAR_RECOV: 到时结束
            elif phase == "CLEAR_RECOV" and t >= phase_end:
                mark("DONE", "恢复观察完成")
                break

            if t > args.timeout:
                mark("TIMEOUT", "超时未完成，当前阶段 %s" % phase)
                break

            time.sleep(max(0, args.interval - (time.time() - now)))

        # 结束时确保轴停
        try:
            L.wr("AAbsTrgt=%d" % num(L.rd("APosRef")))
        except Exception:
            pass

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    with open(evt_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=("t_s", "state", "note"))
        w.writeheader()
        w.writerows(events)

    print("CSV:", csv_path, "(%d 行)" % len(rows))
    print("事件:", evt_path, "(%d 条)" % len(events))


if __name__ == "__main__":
    main()
