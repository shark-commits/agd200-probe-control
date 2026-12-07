# -*- coding: utf-8 -*-
"""采样档位 vs 噪声 vs 实际更新率：判断是否需要动态应变仪的实测依据。

寄存器 14 是档位（手册 p10）：1=10Hz 2=40Hz 3=640Hz 4=1280Hz
"""
import json
import statistics
import sys
import time

import serial

from read_ccmu import ADDR, crc16

COM_PORT, BAUD = "COM7", 9600
REG_RATE = 14


def build_write(addr, reg, val):
    body = bytes([addr, 0x06, reg >> 8, reg & 0xFF, val >> 8, val & 0xFF])
    c = crc16(body)
    return body + bytes([c & 0xFF, c >> 8])


def read_raw(ser, addr=ADDR, start=0, count=2, timeout=0.4):
    body = bytes([addr, 0x03, start >> 8, start & 0xFF, count >> 8, count & 0xFF])
    c = crc16(body)
    ser.reset_input_buffer()
    ser.write(body + bytes([c & 0xFF, c >> 8]))
    n = 5 + 2 * count
    t0 = time.time()
    buf = b""
    while len(buf) < n and time.time() - t0 < timeout:
        buf += ser.read(n - len(buf))
    if len(buf) < n or buf[0] != addr or buf[1] != 0x03:
        return None
    return buf


def signed32(lo, hi):
    v = ((hi & 0xFFFF) << 16) | (lo & 0xFFFF)
    return v - (1 << 32) if v & 0x80000000 else v


def sample(ser, seconds=2.0):
    vals = []
    times = []
    t0 = time.time()
    changes = 0
    last = None
    while time.time() - t0 < seconds:
        buf = read_raw(ser)
        if buf is None:
            continue
        lo = (buf[3] << 8) | buf[4]      # 模块寄存器为大端
        hi = (buf[5] << 8) | buf[6]
        v = signed32(lo, hi) / 10.0
        vals.append(v)
        times.append(time.time())
        if last is not None and v != last:
            changes += 1
        last = v
    if not vals:
        return None
    el = time.time() - t0
    # 只取后 2/3，避开换档瞬态
    k = len(vals) // 3
    v2 = vals[k:]
    # 相同值连续段长度 → 真实更新周期
    runs = []
    run = 1
    for i in range(1, len(v2)):
        if v2[i] == v2[i - 1]:
            run += 1
        else:
            runs.append(run)
            run = 1
    runs.append(run)
    poll_dt = (times[-1] - times[0]) / max(len(times) - 1, 1)
    med_run = statistics.median(runs)
    return {"n": len(v2), "poll_hz": round(1.0 / poll_dt, 0),
            "update_hz_run": round(1.0 / (med_run * poll_dt), 1),
            "pp_ue": round(max(v2) - min(v2), 2),
            "std_ue": round(statistics.pstdev(v2), 3),
            "mean_ue": round(sum(v2) / len(v2), 2)}


def main():
    out = {"ok": False, "gears": {}}
    ser = serial.Serial(COM_PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.15)
    try:
        for gear in [1, 2, 3, 4]:
            ser.write(build_write(ADDR, REG_RATE, gear))
            time.sleep(1.5)
            ser.reset_input_buffer()
            r = sample(ser, 3.0)
            out["gears"]["%d" % gear] = r
            print("档位 %d：%s" % (gear, r), flush=True)
        # 恢复 1280 Hz 档
        ser.write(build_write(ADDR, REG_RATE, 4))
        time.sleep(0.3)
        out["restored_gear"] = 4
        out["ok"] = True
    finally:
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
