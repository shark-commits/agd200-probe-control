# -*- coding: utf-8 -*-
"""实测 CMCU-06A 的 Modbus 轮询速率与抖动。

只看两件事：
  1. 每秒能读回多少次（决定闭环上限）；
  2. 相邻两次读取的间隔稳不稳（决定控制周期抖不抖）。
不修改模块任何配置。
"""
import json
import statistics
import sys
import time

import serial

sys.path.insert(0, ".")
from read_ccmu import BAUD, PORT, read_regs, to_signed32  # noqa: E402

DURATION = 3.0


def main():
    out = {"ok": False, "port": PORT, "baud": BAUD, "duration_s": DURATION}
    ser = serial.Serial(PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    try:
        stamps = []
        vals = []
        t0 = time.perf_counter()
        fails = 0
        while time.perf_counter() - t0 < DURATION:
            r, _raw = read_regs(ser, 0, 2, timeout=0.2)
            if r and len(r) >= 2:
                stamps.append(time.perf_counter())
                vals.append(to_signed32(r[0], r[1]) / 10.0)
            else:
                fails += 1
        elapsed = time.perf_counter() - t0
        n = len(stamps)
        out["reads"] = n
        out["fails"] = fails
        out["hz"] = round(n / elapsed, 1) if elapsed > 0 else 0
        if n >= 2:
            dts = [(stamps[i] - stamps[i - 1]) * 1000 for i in range(1, n)]
            out["dt_ms_median"] = round(statistics.median(dts), 2)
            out["dt_ms_max"] = round(max(dts), 2)
            out["dt_ms_min"] = round(min(dts), 2)
            out["dt_ms_stdev"] = round(statistics.pstdev(dts), 2)
        if vals:
            out["value_range_ue"] = [min(vals), max(vals)]
            out["value_spread_ue"] = round(max(vals) - min(vals), 2)
        out["ok"] = n > 0
    finally:
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
