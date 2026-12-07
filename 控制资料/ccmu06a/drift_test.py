# -*- coding: utf-8 -*-
"""测应变零点漂移，并对比关闭「动态跟踪」前后的差别。

背景：闭环空跑时，8 s 内相对应变从 −0.1 漂到 −0.89（约 0.1 με/s），
      而 seeking 阶段的接触阈值只有 0.5 με，漂移会把「没接触」误判成「已接触」。
嫌疑：寄存器 18「动态跟踪」在追踪缓慢变化，人为制造漂移。

用法：
  python drift_test.py            只测当前配置的漂移
  python drift_test.py --off      关闭动态跟踪后再测
  python drift_test.py --on       恢复动态跟踪=1
"""
import json
import sys
import time

import serial

sys.path.insert(0, ".")
from read_ccmu import ADDR, BAUD, PORT, crc16, read_regs, to_signed32  # noqa: E402

REG_TRACK = 18
REG_WP = 23
DURATION = 10.0


def write_reg(ser, reg, value, timeout=0.4):
    p = bytes([ADDR, 0x06, reg >> 8, reg & 0xFF, value >> 8, value & 0xFF])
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
    return len(resp) >= 8 and resp[:8] == req


def sample_trend(ser, duration):
    ts, vs = [], []
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < duration:
        r, _ = read_regs(ser, 0, 2, timeout=0.2)
        if r and len(r) >= 2:
            ts.append(time.perf_counter() - t0)
            vs.append(to_signed32(r[0], r[1]) / 10.0)
        time.sleep(0.01)
    if len(ts) < 5:
        return None
    # 最小二乘斜率
    n = len(ts)
    mt = sum(ts) / n
    mv = sum(vs) / n
    num = sum((ts[i] - mt) * (vs[i] - mv) for i in range(n))
    den = sum((t - mt) ** 2 for t in ts)
    slope = num / den if den else 0.0
    return {
        "n": n,
        "mean": round(mv, 3),
        "min": round(min(vs), 3),
        "max": round(max(vs), 3),
        "span": round(max(vs) - min(vs), 3),
        "slope_ue_per_s": round(slope, 4),
        "drift_over_120s": round(slope * 120, 2),
    }


def main():
    out = {"ok": False, "duration_s": DURATION}
    ser = serial.Serial(PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    try:
        cur, _ = read_regs(ser, REG_TRACK, 1)
        out["track_before"] = cur[0] if cur else None

        if "--off" in sys.argv:
            write_reg(ser, REG_WP, 1)
            time.sleep(0.1)
            out["write_ok"] = write_reg(ser, REG_TRACK, 0)
            time.sleep(0.3)
            write_reg(ser, REG_WP, 0)
        elif "--on" in sys.argv:
            write_reg(ser, REG_WP, 1)
            time.sleep(0.1)
            out["write_ok"] = write_reg(ser, REG_TRACK, 1)
            time.sleep(0.3)
            write_reg(ser, REG_WP, 0)

        cur, _ = read_regs(ser, REG_TRACK, 1)
        out["track_after"] = cur[0] if cur else None
        out["trend"] = sample_trend(ser, DURATION)
        out["ok"] = out["trend"] is not None
    finally:
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
