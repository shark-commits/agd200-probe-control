# -*- coding: utf-8 -*-
"""实时应变监测：建基线后打印所有超过阈值的跳变。

用法：python watch.py [seconds] [threshold_ue]
只读 CMCU-06A，不动电机。结束时给出峰值、峰值时刻与判定。
"""
import csv
import json
import os
import statistics
import sys
import time

from force_control import COM_PORT, BAUD, read_strain, serial


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 40.0
    thr = float(sys.argv[2]) if len(sys.argv) > 2 else 0.8
    out = {"ok": False, "seconds": seconds, "thr_ue": thr}
    ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    try:
        base_vals = []
        t0 = time.time()
        while time.time() - t0 < 0.8:
            v = read_strain(ser)
            if v is not None:
                base_vals.append(v)
        if not base_vals:
            out["error"] = "读不到应变"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        base = statistics.median(base_vals)
        out["baseline_ue"] = round(base, 2)
        print("READY  基线 %.2f με（n=%d）  窗口 %.0f s  阈值 %.1f με —— 现在压探针"
              % (base, len(base_vals), seconds, thr), flush=True)

        csv_path = "data/watch_%s.csv" % time.strftime("%Y%m%d_%H%M%S")
        os.makedirs("data", exist_ok=True)
        cf = open(csv_path, "w", newline="", encoding="utf-8-sig")
        cw = csv.writer(cf)
        cw.writerow(["t_s", "raw_ue", "delta_ue"])
        out["csv"] = csv_path

        t_start = time.time()
        peak = 0.0
        peak_t = None
        events = []
        last_beat = 0.0
        last_event = -1.0
        buf = []
        while time.time() - t_start < seconds:
            v = read_strain(ser)
            now = time.time()
            if v is None:
                continue
            d = v - base
            cw.writerow([round(now - t_start, 4), round(v, 2), round(d, 2)])
            buf.append(d)
            if len(buf) > 12:
                buf.pop(0)
            sm = statistics.median(buf)
            if abs(sm) > abs(peak):
                peak, peak_t = sm, now - t_start
            if abs(sm) > thr and (now - last_event) > 0.15:
                events.append({"t": round(now - t_start, 2), "delta_ue": round(sm, 2),
                               "raw_ue": round(v, 2)})
                print("  ★ t=%5.2f s  Δ=%+7.2f με  raw=%.2f" % (now - t_start, sm, v), flush=True)
                last_event = now
            if now - last_beat > 5.0:
                print("  · t=%5.1f s  当前 Δ=%+6.2f με  峰值 %+7.2f με"
                      % (now - t_start, sm, peak), flush=True)
                last_beat = now

        out["peak_ue"] = round(peak, 2)
        out["peak_t"] = round(peak_t, 2) if peak_t is not None else None
        out["events"] = events
        out["n_events"] = len(events)
        out["verdict"] = ("有响应：机械链路通" if abs(peak) > thr else
                          "无响应：探针与应变梁之间没传力")
        print("结果：峰值 %+.2f με @ t=%s s，事件 %d 个 → %s"
              % (peak, out["peak_t"], len(events), out["verdict"]), flush=True)
        out["ok"] = True
    finally:
        try:
            cf.close()
        except Exception:
            pass
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
