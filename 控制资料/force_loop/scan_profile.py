# -*- coding: utf-8 -*-
"""全行程剖面：从最高处匀速下探到机械下限，逐点记录 pos 与应变。

不做接触判定（避免判据漏检），只在 |Δ应变| 超限时停，用于看清
「阶跃=接触」还是「斜坡=线缆拖拽」。

用法：python scan_profile.py [speed] [limit_ue]
"""
import csv
import json
import os
import statistics
import sys
import time

from force_control import (Agito, COM_PORT, BAUD, read_strain, serial,
                           move_to, precheck, LOOP_MS)


def main():
    speed = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    limit = float(sys.argv[2]) if len(sys.argv) > 2 else 60.0
    out = {"ok": False, "speed": speed, "limit_ue": limit}
    os.makedirs("data", exist_ok=True)
    path = "data/profile_%s.csv" % time.strftime("%Y%m%d_%H%M%S")
    ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    ag = Agito()
    f = open(path, "w", newline="", encoding="utf-8-sig")
    w = csv.writer(f)
    w.writerow(["t_s", "pos", "raw_ue", "rel_ue", "rate_ue_s"])
    try:
        ok, info = precheck(ag)
        out.update(info)
        if not ok:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        rev, fwd = ag.limits()
        pos_top, err = move_to(ag, -29000, speed=3000, label="上升")
        if err:
            out["error"] = err
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        out["pos_top"] = pos_top

        vals = []
        t0 = time.time()
        while time.time() - t0 < 1.0:
            v = read_strain(ser)
            if v is not None:
                vals.append(v)
        zero = statistics.median(vals) if vals else None
        if zero is None:
            out["error"] = "读不到应变"
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 1
        out["zero_ue"] = round(zero, 2)
        print("最高处 pos=%d，零点 %.2f με，以 %+d counts/s 下探，|Δ|>%.0f με 停"
              % (pos_top, zero, speed, limit), flush=True)

        t0 = time.time()
        filt = last_filt = last_t = None
        prev_pos = None
        still = 0
        stop_reason = None
        while True:
            now = time.time()
            elapsed = now - t0
            if elapsed > 120:
                stop_reason = "超时"
                break
            raw = read_strain(ser)
            st = ag.state() or {}
            if st.get("pos") is None:
                stop_reason = "读状态失败"
                break
            if st.get("fault") not in (0, None):
                stop_reason = "故障 %s" % st["fault"]
                break
            pos = st["pos"]
            if prev_pos is not None:
                still = still + 1 if abs(pos - prev_pos) < 4 else 0
                if still >= 3:
                    stop_reason = "机械下限 pos=%d" % pos
                    break
            prev_pos = pos
            if raw is None:
                time.sleep(LOOP_MS / 1000.0)
                continue
            rel = raw - zero
            filt = rel if filt is None else 0.6 * rel + 0.4 * filt
            rate = 0.0
            if last_t is not None and last_filt is not None:
                dt = now - last_t
                if dt > 1e-6:
                    rate = (filt - last_filt) / dt
            last_filt, last_t = filt, now
            w.writerow([round(elapsed, 4), pos, round(raw, 2), round(rel, 2), round(rate, 1)])
            if elapsed - out.get("_lp", -9) > 2.0:
                print("  t=%5.1f pos=%7d rel=%8.2f rate=%8.1f" % (elapsed, pos, rel, rate), flush=True)
                out["_lp"] = elapsed
            if abs(rel) > limit:
                stop_reason = "|Δ|=%.1f με 超过 %.0f" % (abs(rel), limit)
                break
            ag.jog(speed)
            time.sleep(LOOP_MS / 1000.0)

        ag.stop()
        time.sleep(0.3)
        out["stop_reason"] = stop_reason
        out["pos_stop"] = (ag.state() or {}).get("pos")
        print("停止：%s  pos=%s" % (stop_reason, out["pos_stop"]), flush=True)
        back, e2 = move_to(ag, -29000, speed=3000, label="回顶")
        out["pos_back"] = back
        out["final"] = ag.state()
        out["csv"] = path
        out["ok"] = True
    finally:
        ag.stop()
        f.close()
        ag.close()
        ser.close()
    out.pop("_lp", None)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
