# -*- coding: utf-8 -*-
"""读 CMCU-06A 三合一应变变送器（USB-CDC，Modbus-RTU）。

寄存器定义（说明书 V5.70）：
  0~1  最终数据，低位在前，32 位有符号，单位 0.1 με
  12   分度值（默认 1）
  13   PGA（默认 128）
  14   采样速率 Hz（10/40/640/1280，默认 10）
  15   模块地址（默认 1）
  16   波特率档（默认 3）
  17   平均滤波值（默认 5）
  18   动态跟踪（默认 1）

用法： python read_ccmu.py [COM口] [波特率]
"""
import json
import sys
import time

import serial

# 默认串口与波特率。命令行覆盖只在「直接运行本脚本」时生效——
# 被别的脚本 import 时绝不能读 sys.argv，否则会把别人的参数当成端口名。
PORT = "COM7"
BAUD = 9600
ADDR = 1


def crc16(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def build(addr, func, start, count):
    p = bytes([addr, func, start >> 8, start & 0xFF, count >> 8, count & 0xFF])
    c = crc16(p)
    return p + bytes([c & 0xFF, (c >> 8) & 0xFF])


def read_regs(ser, start, count, timeout=0.4):
    req = build(ADDR, 0x03, start, count)
    ser.reset_input_buffer()
    ser.write(req)
    ser.flush()
    need = 5 + count * 2
    resp = b""
    t0 = time.time()
    while len(resp) < need and time.time() - t0 < timeout:
        chunk = ser.read(need - len(resp))
        if chunk:
            resp += chunk
    if len(resp) < need:
        return None, resp
    if crc16(resp[:-2]) != (resp[-2] | (resp[-1] << 8)):
        return None, resp
    if resp[1] & 0x80:
        return None, resp
    n = resp[2]
    data = resp[3:3 + n]
    regs = [(data[i] << 8) | data[i + 1] for i in range(0, n, 2)]
    return regs, resp


def to_signed32(lo, hi):
    v = (hi << 16) | lo
    return v - 0x100000000 if v >= 0x80000000 else v


def main():
    global PORT, BAUD
    if len(sys.argv) > 1:
        PORT = sys.argv[1]
    if len(sys.argv) > 2:
        BAUD = int(sys.argv[2])
    out = {"ok": False, "port": PORT, "baud": BAUD}
    try:
        ser = serial.Serial(PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.3)
    except Exception as exc:
        out["error"] = "%s: %s" % (type(exc).__name__, exc)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 1

    try:
        regs, raw = read_regs(ser, 0, 2)
        out["data_frame"] = raw.hex() if raw else None
        if regs and len(regs) >= 2:
            v = to_signed32(regs[0], regs[1])
            out["value_counts"] = v
            out["microstrain"] = v / 10.0
            out["unit_note"] = "0.1 με/LSB"

        cfg, raw2 = read_regs(ser, 12, 7)
        out["cfg_frame"] = raw2.hex() if raw2 else None
        if cfg and len(cfg) >= 7:
            out["config"] = {
                "分度值": cfg[0], "PGA": cfg[1], "采样率Hz": cfg[2],
                "模块地址": cfg[3], "波特率档": cfg[4],
                "平均滤波": cfg[5], "动态跟踪": cfg[6],
            }

        samples = []
        for _ in range(12):
            r, _ = read_regs(ser, 0, 2)
            if r and len(r) >= 2:
                samples.append(to_signed32(r[0], r[1]) / 10.0)
            time.sleep(0.08)
        out["samples_ue"] = samples
        if len(samples) >= 2:
            out["spread_ue"] = round(max(samples) - min(samples), 3)
        out["ok"] = bool(out.get("data_frame"))
    finally:
        ser.close()

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
