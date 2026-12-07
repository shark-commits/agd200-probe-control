# -*- coding: utf-8 -*-
"""量两端机械行程，并在两端各读一次应变。

用法：python find_end.py up    # 向上（负方向）摸到停
      python find_end.py down  # 向下（正方向）摸到停

每端都低速逼近（300 counts/s），位置连续 2 个 50 ms 窗口不动即停，
避免像 400 counts/s 那次一样顶出 1007/1044 保护。
"""
import json
import sys
import time

from force_control import Agito, COM_PORT, BAUD, read_strain, serial

SPEED = 300          # counts/s，慢速逼近，减小顶死时的电流
WINDOW = 0.05
STILL_LIMIT = 2      # 连续 2 个窗口不动即判停
STILL_COUNTS = 5


def snap(ser, n=40):
    vals = []
    for _ in range(n):
        v = read_strain(ser)
        if v is not None:
            vals.append(v)
        time.sleep(0.005)
    if not vals:
        return None
    vals.sort()
    return {"med": round(vals[len(vals) // 2], 2), "min": round(vals[0], 2),
            "max": round(vals[-1], 2)}


def main():
    direction = (sys.argv[1] if len(sys.argv) > 1 else "up").lower()
    speed = abs(int(sys.argv[2])) if len(sys.argv) > 2 else 300
    sign = -1 if direction == "up" else 1
    out = {"ok": False, "direction": direction, "speed": speed * sign}
    ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    ag = Agito()
    try:
        st = ag.state() or {}
        out["start"] = st
        out["strain_start"] = snap(ser)
        print("起点 pos=%s  strain=%s" % (st.get("pos"), out["strain_start"]), flush=True)

        prev = st.get("pos")
        still = 0
        stop_pos = None
        t0 = time.time()
        ag.jog(speed * sign)
        time.sleep(0.35)          # 起步宽限：死限位上反向脱开需要时间
        prev = (ag.state() or {}).get("pos", prev)
        while time.time() - t0 < 200:
            time.sleep(WINDOW)
            st = ag.state() or {}
            if st.get("pos") is None:
                out["error"] = "读状态失败"
                break
            if st.get("fault") not in (0, None):
                out["fault"] = st["fault"]
                stop_pos = prev
                break
            pos = st["pos"]
            still = still + 1 if abs(pos - prev) < STILL_COUNTS else 0
            prev = pos
            if still >= STILL_LIMIT:
                stop_pos = pos
                break
            if int((time.time() - t0) * 4) != int((time.time() - t0 - WINDOW) * 4):
                pass
        ag.stop()
        time.sleep(0.4)
        out["stop_pos"] = stop_pos
        out["elapsed_s"] = round(time.time() - t0, 1)
        out["strain_stop"] = snap(ser)
        out["final"] = ag.state()
        print("停点 pos=%s（用时 %.1f s，故障 %s）  strain=%s"
              % (stop_pos, out["elapsed_s"], out.get("fault", 0), out["strain_stop"]),
              flush=True)
        a = (out["strain_start"] or {}).get("med")
        b = (out["strain_stop"] or {}).get("med")
        if a is not None and b is not None:
            out["delta_strain"] = round(b - a, 2)
        out["ok"] = stop_pos is not None
    finally:
        ag.stop()
        ag.close()
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
