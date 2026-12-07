# -*- coding: utf-8 -*-
"""设置 CMCU-06A 采样率档位（寄存器 14 是档位，不是 Hz）。

1=10Hz  2=40Hz  3=640Hz  4=1280Hz   （手册 2.2.7）

用法： python set_rate.py 4
"""
import json
import sys
import time

import serial

sys.path.insert(0, ".")
from read_ccmu import ADDR, crc16, read_regs, to_signed32  # noqa: E402

# 不从 read_ccmu 导入 PORT/BAUD：那个模块在导入时会读 sys.argv，
# 本脚本的第一个参数是档位，会被误当成串口名。
PORT = "COM7"
BAUD = 9600

REG_RATE = 14
REG_WP = 23
GEAR_NAME = {1: "10Hz", 2: "40Hz", 3: "640Hz", 4: "1280Hz"}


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


def measure(ser, seconds=1.0):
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
    return {
        "poll_hz": round(len(vals) / (time.perf_counter() - t0), 0),
        "changes": changes,
        "update_hz": round(changes / span, 1),
        "value_span_ue": round((max(vals) - min(vals)) / 10.0, 2) if vals else None,
    }


def main():
    gear = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    if gear not in GEAR_NAME:
        print("档位只能是 1/2/3/4")
        return 2
    out = {"ok": False, "target_gear": gear, "target_hz": GEAR_NAME[gear]}
    ser = serial.Serial(PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
    try:
        before, _ = read_regs(ser, REG_RATE, 1)
        out["gear_before"] = before[0] if before else None

        write_reg(ser, REG_WP, 1)
        time.sleep(0.1)
        out["echo_ok"] = write_reg(ser, REG_RATE, gear)
        time.sleep(0.3)

        after, _ = read_regs(ser, REG_RATE, 1)
        out["gear_after"] = after[0] if after else None
        out["measure"] = measure(ser, 1.0)

        write_reg(ser, REG_WP, 0)      # 恢复写保护
        wp, _ = read_regs(ser, REG_WP, 1)
        out["write_protect"] = wp[0] if wp else None

        out["ok"] = out["gear_after"] == gear
        out["verdict"] = ("已切到档位 %d（%s），实测数据更新 %s Hz、峰峰 %s με"
                          % (gear, GEAR_NAME[gear], out["measure"]["update_hz"],
                             out["measure"]["value_span_ue"])
                          if out["ok"] else "写入未生效")
    finally:
        ser.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
