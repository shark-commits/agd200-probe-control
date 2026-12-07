# -*- coding: utf-8 -*-
"""链路时序基准：为控制带宽论证提供实测数字。

测四项：
  1) Modbus 单帧读取延迟（读 2 个寄存器）
  2) 三取中值读应变的延迟
  3) 常驻会话往返（probe 状态 / jograw 停止）
  4) 一个完整控制周期的可达频率
  5) 指令到位置开始变化的延迟（只发 Stop 与 +300 counts/s 短点动）
"""
import json
import statistics
import sys
import time

from force_control import (Agito, COM_PORT, BAUD, read_strain, serial)
from read_ccmu import read_regs


def stats(xs):
    xs = sorted(xs)
    n = len(xs)
    return {"n": n, "p50_ms": round(xs[n // 2] * 1000, 2),
            "p95_ms": round(xs[int(n * 0.95)] * 1000, 2),
            "max_ms": round(xs[-1] * 1000, 2),
            "hz": round(1.0 / statistics.median(xs), 1) if xs[n // 2] > 0 else None}


def main():
    out = {"ok": False}
    ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    ag = Agito()
    try:
        # 当前采样档位
        regs, err = read_regs(ser, 14, 1, timeout=0.3)
        out["reg14_rate_gear"] = regs[0] if regs else None

        # 1) 单帧
        t = []
        for _ in range(1500):
            t0 = time.perf_counter()
            read_regs(ser, 0, 2, timeout=0.1)
            t.append(time.perf_counter() - t0)
        out["modbus_single"] = stats(t)

        # 2) 三取中值
        t = []
        for _ in range(400):
            t0 = time.perf_counter()
            read_strain(ser)
            t.append(time.perf_counter() - t0)
        out["strain_3try"] = stats(t)

        # 3) 会话往返
        t = []
        for _ in range(60):
            t0 = time.perf_counter()
            ag.state()
            t.append(time.perf_counter() - t0)
        out["shell_state_probe"] = stats(t)

        t = []
        for _ in range(40):
            t0 = time.perf_counter()
            ag.jog(0)
            t.append(time.perf_counter() - t0)
        out["shell_jograw"] = stats(t)

        # 4) 完整周期
        t = []
        for _ in range(120):
            t0 = time.perf_counter()
            read_strain(ser)
            ag.jog(0)
            t.append(time.perf_counter() - t0)
        out["cycle_strain_plus_cmd"] = stats(t)

        t = []
        for _ in range(60):
            t0 = time.perf_counter()
            read_strain(ser)
            ag.state()
            ag.jog(0)
            t.append(time.perf_counter() - t0)
        out["cycle_full"] = stats(t)

        # 5) 指令到位置响应
        st = ag.state() or {}
        out["pos_before"] = st.get("pos")
        time.sleep(0.2)
        t0 = time.perf_counter()
        ag.jog(300)                      # +300 counts/s = 15 μm/s，很短
        lat = None
        pos0 = st.get("pos")
        while time.perf_counter() - t0 < 0.6:
            p = (ag.state() or {}).get("pos")
            if p is not None and pos0 is not None and abs(p - pos0) >= 5:
                lat = time.perf_counter() - t0
                break
        ag.stop()
        out["jog_to_motion_ms"] = round(lat * 1000, 1) if lat else None
        time.sleep(0.3)
        out["pos_after"] = (ag.state() or {}).get("pos")
        out["ok"] = True
    finally:
        ag.jog(0)
        ag.close()
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
