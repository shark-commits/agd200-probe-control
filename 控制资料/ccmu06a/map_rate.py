# -*- coding: utf-8 -*-
"""建立“写入值 → 读回值 → 实际数据更新率”的对应关系。

背景：写 1280 后 reg14 读回 1，不是 1280。怀疑寄存器存的是档位索引而非 Hz。
做法：依次写若干候选值，每次写后读回并实测数据更新率。

采样率不涉及硬件动作，反复写安全；结束后把写保护恢复成 0。
"""
import json
import sys
import time

import serial

sys.path.insert(0, ".")
from read_ccmu import ADDR, BAUD, PORT, crc16, read_regs, to_signed32  # noqa: E402

REG_RATE = 14
REG_WP = 23
CANDIDATES = [0, 1, 2, 3, 10, 40, 640, 1280]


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


def measure(ser, seconds=0.8):
    """返回 (poll_hz, 相邻读数发生变化的次数)"""
    stamps = []
    vals = []
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < seconds:
        r, _ = read_regs(ser, 0, 2, timeout=0.2)
        if r and len(r) >= 2:
            stamps.append(time.perf_counter())
            vals.append(to_signed32(r[0], r[1]))
    changes = sum(1 for i in range(1, len(vals)) if vals[i] != vals[i - 1])
    span = (stamps[-1] - stamps[0]) if len(stamps) > 1 else 1e-9
    return round(len(vals) / (time.perf_counter() - t0), 0), changes, round(changes / span, 1)


def main():
    out = {"ok": False, "trials": []}
    ser = serial.Serial(PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    try:
        write_reg(ser, REG_WP, 1)          # 关闭写保护
        time.sleep(0.1)

        for v in CANDIDATES:
            ok = write_reg(ser, REG_RATE, v)
            time.sleep(0.3)
            back, _ = read_regs(ser, REG_RATE, 1)
            poll, changes, upd = measure(ser, 0.8)
            out["trials"].append({
                "write": v, "echo_ok": ok,
                "read_back": back[0] if back else None,
                "poll_hz": poll, "changes": changes, "update_hz": upd,
            })
            print("write %-5s -> read %-5s  poll=%-6s changes=%-4s update≈%s Hz"
                  % (v, back[0] if back else None, poll, changes, upd))

        # 恢复到手册默认 10 Hz，并恢复写保护
        write_reg(ser, REG_RATE, 10)
        time.sleep(0.2)
        back, _ = read_regs(ser, REG_RATE, 1)
        out["restored_rate"] = back[0] if back else None
        write_reg(ser, REG_WP, 0)
        wp, _ = read_regs(ser, REG_WP, 1)
        out["write_protect_restored"] = wp[0] if wp else None
        out["ok"] = True
    finally:
        ser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
