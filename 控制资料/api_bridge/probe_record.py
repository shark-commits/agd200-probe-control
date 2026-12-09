# -*- coding: utf-8 -*-
"""控制器内恒力闭环的测试记录工具。

每次测试自动写 CSV 与 PNG 到 AGD200采集数据/，命名 <测试名>_<YYYYMMDD>_<HHMMSS>.csv/.png。

用法：
    python probe_record.py --name 控制器内比例步距保持 --seconds 30
    python probe_record.py --name 下探接触 --seconds 12 --interval 0.02

采样列：
    t_s        本行开始读取时的相对时间 s（各字段依次读取）
    pos        实际位置 counts
    posref     规划参考位置 counts
    cmdpos     UPL 指令位置 counts
    velref     参考速度 counts/s
    poserr     跟随误差 counts
    input_mv   模拟输入 mV
    zero_mv    零点 mV
    drop_mv    压降 mV
    state      0 idle / 1 approach / 2 hold / 3 stopped
    step       上一次修正步距 counts
    stable     停稳标志
    loops      程序循环计数
    err        程序错误码
"""
import argparse
import csv
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agd_link import Link

DATA_DIR = os.path.abspath(os.environ.get(
    "AGD200_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "AGD200采集数据")))
FIELDS = ("t_s", "pos", "posref", "cmdpos", "velref", "poserr", "input_mv",
          "zero_mv", "drop_mv", "state", "step", "stable", "loops", "err")


def num(text):
    """控制器应答可能带前缀，取最后一个可解析的整数。"""
    s = str(text).strip()
    if "ERR" in s.upper():
        raise ValueError(f"控制器应答错误 {s}")
    for tok in reversed(s.replace(",", " ").split()):
        try:
            return int(float(tok))
        except ValueError:
            continue
    raise ValueError("无法解析: %r" % text)


def read_all(L):
    return {
        "pos": num(L.rd("APos")),
        "posref": num(L.rd("AGenData[17]")),
        "cmdpos": num(L.rd("AGenData[11]")),
        "velref": num(L.rd("AGenData[19]")),
        "poserr": num(L.rd("AGenData[18]")),
        "input_mv": num(L.rd("AAInPort[1]")),
        "zero_mv": num(L.rd("AGenData[2]")),
        "drop_mv": num(L.rd("AGenData[9]")),
        "state": num(L.rd("AGenData[8]")),
        "step": num(L.rd("AGenData[30]")),
        "stable": num(L.rd("AGenData[28]")),
        "loops": num(L.rd("AGenData[10]")),
        "err": num(L.rd("AProgError[1]")),
    }


def plot(rows, png_path, title, target=50, band=6):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["SimHei"]
    plt.rcParams["axes.unicode_minus"] = False

    t = [r["t_s"] for r in rows]
    drop = [r["drop_mv"] for r in rows]
    state = [r["state"] for r in rows]

    fig, axes = plt.subplots(2, 1, figsize=(10, 6.4), sharex=True,
                             gridspec_kw={"height_ratios": [3, 2]})

    ax = axes[0]
    ax.plot(t, drop, color="#c0392b", lw=1.0, label="压降")
    ax.axhline(target, color="#2c3e50", ls="--", lw=1.0, label="目标 %d mV" % target)
    ax.axhspan(target - band, target + band, color="#3498db", alpha=0.12,
               label="容差 ±%d mV" % band)
    ax.set_ylabel("压降 (mV)")
    ax.grid(alpha=0.3)
    ax.legend(loc="upper right", fontsize=9)

    ax2 = axes[1]
    if any(r.get("cmdpos") not in (None, "") for r in rows):
        cmdpos = [float(r["cmdpos"]) if r.get("cmdpos") not in (None, "") else float("nan")
                  for r in rows]
        ax2.plot(t, cmdpos, color="#d35400", lw=2.0, ls="--", label="UPL 指令位置")
    ax2.plot(t, [r["posref"] for r in rows], color="#2980b9", lw=1.6,
             ls=":", label="规划参考位置")
    ax2.plot(t, [r["pos"] for r in rows], color="#16a085", lw=0.9, label="实际位置")
    ax2.set_ylabel("位置 (counts)")
    ax2.set_xlabel("时间 (s)")
    ax2.grid(alpha=0.3)
    ax2.legend(loc="upper right", fontsize=9)

    for a in axes:
        for i in range(1, len(t)):
            if state[i] != state[i - 1]:
                a.axvline(t[i], color="#7f8c8d", ls=":", lw=0.8)

    hold = [r["drop_mv"] for r in rows if r["state"] == 2]
    if hold:
        m = sum(hold) / len(hold)
        sd = (sum((x - m) ** 2 for x in hold) / len(hold)) ** 0.5
        inband = sum(1 for x in hold if target - band <= x <= target + band)
        axes[0].set_title("%s\n保持段：均值 %.1f mV  标准差 %.2f mV  带内率 %.0f%%（%d 点）"
                          % (title, m, sd, 100.0 * inband / len(hold), len(hold)),
                          fontsize=11)
    else:
        axes[0].set_title(title, fontsize=11)

    fig.tight_layout()
    fig.savefig(png_path, dpi=150)
    plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True, help="测试名，用于文件名")
    ap.add_argument("--seconds", type=float, default=20.0)
    ap.add_argument("--interval", type=float, default=0.05, help="采样间隔 s")
    ap.add_argument("--ip", default=os.environ.get("AGD200_IP", "172.1.1.101"))
    args = ap.parse_args(argv)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = "%s_%s" % (args.name, stamp)
    csv_path = os.path.join(DATA_DIR, base + ".csv")
    png_path = os.path.join(DATA_DIR, base + ".png")
    os.makedirs(DATA_DIR, exist_ok=True)

    rows = []
    print("开始记录 %.1f s，间隔 %.0f ms -> %s" % (args.seconds, args.interval * 1000, base))
    with Link(ip=args.ip) as L:
        t0 = time.time()
        while True:
            t = time.time() - t0
            if t > args.seconds:
                break
            try:
                d = read_all(L)
            except Exception as exc:
                print("  采样失败: %s" % exc)
                break
            d["t_s"] = round(t, 3)
            rows.append(d)
            if len(rows) % 20 == 0:
                print("  t=%5.1fs pos=%-7d drop=%3d mV state=%d step=%d"
                      % (t, d["pos"], d["drop_mv"], d["state"], d["step"]))
            time.sleep(args.interval)

    if not rows:
        print("没有采到数据")
        return 2

    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})
    print("CSV: %s (%d 行)" % (csv_path, len(rows)))

    try:
        plot(rows, png_path, args.name)
        print("PNG: %s" % png_path)
    except Exception as exc:
        print("绘图失败: %s" % exc)

    hold = [r["drop_mv"] for r in rows if r["state"] == 2]
    if hold:
        m = sum(hold) / len(hold)
        sd = (sum((x - m) ** 2 for x in hold) / len(hold)) ** 0.5
        inband = sum(1 for x in hold if 44 <= x <= 56)
        print("保持段：均值 %.1f mV  标准差 %.2f mV  带内率 %.0f%%（%d 点）"
              % (m, sd, 100.0 * inband / len(hold), len(hold)))
    states = sorted(set(r["state"] for r in rows))
    print("出现过的状态:", states)
    errs = sorted(set(r["err"] for r in rows))
    print("错误码:", errs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
