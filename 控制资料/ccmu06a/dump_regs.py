# -*- coding: utf-8 -*-
"""把 CMCU-06A 的寄存器 0~29 全部读出来，看清真实布局。

只读。用来确认“文档地址 vs 实际地址”是否一致，
以及采样率到底落在哪个寄存器上。
"""
import json
import sys

import serial

sys.path.insert(0, ".")
from read_ccmu import BAUD, PORT, read_regs, to_signed32  # noqa: E402

NAMES = {
    0: "最终数据 低16位", 1: "最终数据 高16位",
    12: "分度值", 13: "PGA", 14: "采样速率", 15: "模块地址",
    16: "波特率档", 17: "平均滤波", 18: "动态跟踪", 19: "蠕变跟踪",
    20: "稳定重量开关", 21: "触发寄存器", 22: "命令寄存器", 23: "写保护",
    29: "微应变/应力数据处理", 32: "形变方向",
}


def main():
    out = {"ok": False}
    ser = serial.Serial(PORT, BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.3)
    try:
        rows = {}
        for start in (0, 12, 24):
            regs, raw = read_regs(ser, start, 12, timeout=0.5)
            out["frame_%d" % start] = raw.hex() if raw else None
            if regs:
                for i, v in enumerate(regs):
                    rows[start + i] = v
        out["registers"] = {}
        for i in sorted(rows):
            out["registers"][i] = {"value": rows[i], "name": NAMES.get(i, "")}

        # 用两个寄存器拼 32 位数据
        if 0 in rows and 1 in rows:
            out["data_value"] = to_signed32(rows[0], rows[1])
            out["data_ue"] = out["data_value"] / 10.0

        out["ok"] = bool(rows)
    finally:
        ser.close()

    for i, d in out.get("registers", {}).items():
        print("reg %-3d = %-8s %s" % (i, d["value"], d["name"]))
    print("data =", out.get("data_ue"), "με")
    return 0


if __name__ == "__main__":
    sys.exit(main())
