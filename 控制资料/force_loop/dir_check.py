# -*- coding: utf-8 -*-
"""方向与接触对照：原地读应变 → 往上退 → 再读。

判据：若上退后应变明显下降，说明原先压在工件上（正方向=向下）；
      若应变不变，说明本来就悬空。
"""
import json
import sys
import time

from force_control import Agito, COM_PORT, BAUD, read_strain, serial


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
            "max": round(vals[-1], 2), "n": len(vals)}


def main():
    out = {"ok": False}
    ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    ag = Agito()
    try:
        st = ag.state()
        out["state_now"] = st
        out["strain_now"] = snap(ser)
        print("当前 pos=%s  strain=%s" % (st, out["strain_now"]), flush=True)

        ag.jog(-1000)               # 往上退 1000 counts/s
        time.sleep(1.0)
        ag.stop()
        time.sleep(0.5)
        st2 = ag.state()
        out["state_up"] = st2
        out["strain_up"] = snap(ser)
        out["delta_pos"] = (st2 or {}).get("pos", 0) - (st or {}).get("pos", 0)
        print("上退后 pos=%s  strain=%s  Δpos=%s"
              % (st2, out["strain_up"], out["delta_pos"]), flush=True)

        a = (out["strain_now"] or {}).get("med")
        b = (out["strain_up"] or {}).get("med")
        if a is not None and b is not None:
            out["delta_strain"] = round(b - a, 2)
            out["verdict"] = ("原来压在工件上" if abs(b - a) > 2.0 else "本来就悬空")
            print("Δstrain=%.2f με → %s" % (b - a, out["verdict"]), flush=True)

        out["ok"] = True
        out["final"] = ag.state()
    finally:
        ag.stop()
        ag.close()
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
