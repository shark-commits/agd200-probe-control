# -*- coding: utf-8 -*-
"""把 示波器数据/ 下每一个 CSV 都过一遍：认波形参数、算统计、判定能不能用。"""
import io
import os

import numpy as np
from scipy import signal

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "示波器数据")
MV_PER_UE = 5.0

lines = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    lines.append(s)


def _isnum(s):
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def read_one(path):
    meta, rows = {}, []
    with io.open(path, "r", encoding="utf-8", errors="replace") as f:
        for row in f:
            p = [c.strip() for c in row.strip().split(",")]
            if len(p) < 2 or not p[0]:
                continue
            if not _isnum(p[0]):
                meta[p[0]] = p[1]
                continue
            if _isnum(p[1]):
                rows.append((float(p[0]), float(p[1])))
    a = np.array(rows) if rows else np.zeros((0, 2))
    return meta, a[:, 0], a[:, 1]


def num(meta, key, default=None):
    v = meta.get(key)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def qstep(v):
    """经验量化台阶：相邻不同电平的最小间隔。"""
    u = np.unique(v)
    if len(u) < 3:
        return float("nan")
    d = np.diff(u)
    return float(np.median(d[d > 0]))


files = sorted(f for f in os.listdir(DATA) if f.lower().endswith(".csv"))
say("目录 %s  共 %d 份" % (DATA, len(files)))
say("")
say("=" * 118)
say("%-23s %7s %9s %9s %8s %10s %9s %8s" %
    ("文件", "点数", "采样间隔", "采样率", "窗长", "垂直档", "偏置mV", "台阶mV"))
say("=" * 118)

info = []
for fn in files:
    meta, t, v = read_one(os.path.join(DATA, fn))
    dt = num(meta, "Sample Interval")
    vs = num(meta, "Vertical Scale")
    vo = num(meta, "Vertical Offset")
    n = len(v)
    dur = (t[-1] - t[0]) if n > 1 else 0.0
    fs = 1.0 / dt if dt else float("nan")
    qs = qstep(v) if n > 2 else float("nan")
    say("%-23s %7d %9.1e %9.3g %8.3g %10.3g %9.2f %8.3f" %
        (fn, n, dt if dt else float("nan"), fs, dur,
         vs * 1e3 if vs else float("nan"),
         vo * 1e3 if vo else float("nan"), qs * 1e3))
    info.append(dict(fn=fn, meta=meta, t=t, v=v, n=n, fs=fs, vs=vs, dur=dur, q=qs))

say("")
say("=" * 118)
say("逐份统计与判定（台阶/噪声 的比值决定这份数据能不能用）")
say("=" * 118)
say("%-23s %9s %9s %9s %9s %7s %6s %s" %
    ("文件", "均值mV", "std mV", "Vpp mV", "台阶数", "尖峰", "%s" % "台阶/噪声", "判定"))
say("-" * 118)

usable = []
for d in info:
    fn, v, n, q = d["fn"], d["v"], d["n"], d["q"]
    if n < 100:
        say("%-23s 只有 %d 点 —— 废采（Mem Depth 被设小了）" % (fn, n))
        continue
    x = v - np.median(v)
    sd = x.std()
    pp = np.ptp(v)
    if sd < 1e-12:
        say("%-23s 全程 %.3f mV 一条直线，std=0 —— 示波器没在跑或信号死的，废采"
            % (fn, v.mean() * 1e3))
        continue
    med = signal.medfilt(v, 201 if n > 400 else 21)
    nsp = int(np.sum(np.abs(v - med) > 10e-3))
    ratio = sd / q if q and not np.isnan(q) else float("nan")
    verdict = ""
    if ratio < 3:
        verdict = "垂直档太粗，噪声被台阶吃掉（数字不可信）"
    else:
        usable.append(d)
        verdict = "可用"
    say("%-23s %9.3f %9.4f %9.2f %9.3f %7d %6.1f %s" %
        (fn, v.mean() * 1e3, sd * 1e3, pp * 1e3, pp / q if q else float("nan"),
         nsp, ratio, verdict))

say("")
say("=" * 118)
say("可用的 %d 份：能算噪声，能不能算漂移看窗长够不够" % len(usable))
say("=" * 118)
for d in usable:
    fn, v, t = d["fn"], d["v"], d["t"]
    p = np.polyfit(t - t[0], v, 1)
    seg = np.array_split(v - np.median(v), 5)
    say("  %-22s 窗长 %.3g s  std %.4f mV (%.3f με)  Vpp %.2f mV"
        % (fn, d["dur"], (v - np.median(v)).std() * 1e3,
           (v - np.median(v)).std() * 1e3 / MV_PER_UE, np.ptp(v) * 1e3))
    say("      线性漂移 %+.4f mV/s（%+.3f με/s）  五段均值波动 %.3f mV"
        % (p[0] * 1e3, p[0] * 1e3 / MV_PER_UE,
           (max(s.mean() for s in seg) - min(s.mean() for s in seg)) * 1e3))
    if d["dur"] < 10:
        say("      → 窗长不到 10 s，0.1 με/s 量级的漂移量不出来（只能看噪声）")
    else:
        say("      → 够长，漂移可信")

# ---- 三档低通那组
say("")
say("=" * 118)
say("「三档低通」那三份（50 μs 窗 / 2 GSa/s / 0.5 V·div⁻¹）—— 这个实验为什么看不出差异")
say("=" * 118)
grp = [d for d in info if d["n"] >= 1000 and d["dur"] < 1e-3]
for d in grp:
    v = d["v"]
    say("  %-23s 均值 %.2f mV  std %.4f mV  台阶 %.3f mV  →  噪声只有 %.1f 个台阶"
        % (d["fn"], v.mean() * 1e3, (v - np.median(v)).std() * 1e3,
           d["q"] * 1e3, (v - np.median(v)).std() / d["q"]))
say("  两个毛病叠一起，这份实验本身不成立：")
say("  1) 窗长 50 μs，而 100 Hz 低通的时间常数是 1.6 ms —— 窗口只有时间常数的 3%%，看不出作用")
say("  2) 垂直档 0.5 V/div，台阶 1 mV，噪声 1.3 mV —— 噪声只剩 1 个多台阶，档位差异被量化淹了")
say("  → 「三档低通是否生效」至今没有有效证据。得用长窗 + 10 mV/div 重做。")

# ---------------------------------------------------------------- 盘点图
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
matplotlib.rcParams["axes.unicode_minus"] = False

fig, ax = plt.subplots(2, 2, figsize=(13.5, 8))
fig.suptitle("示波器数据 全目录盘点（10 份里只有 2 份能做噪声统计）", fontsize=13)

# (A) 台阶/噪声 比值
names, ratios, colors = [], [], []
for d in info:
    if d["n"] < 100:
        continue
    x = d["v"] - np.median(d["v"])
    if x.std() < 1e-12:
        continue
    r = x.std() / d["q"]
    names.append(d["fn"].replace("usr_wf_data", "uwd").replace(".csv", ""))
    ratios.append(r)
    colors.append("#2a9d4a" if r >= 3 else "#d1495b")
ax[0, 0].barh(names, ratios, color=colors)
ax[0, 0].axvline(3, color="k", ls="--", lw=1)
ax[0, 0].set_xscale("log")
ax[0, 0].set_xlabel("噪声 / 量化台阶（≥3 这份数据才可信）")
ax[0, 0].set_title("A  先看信不信得过：4 份粗档只有 1.2 个台阶")
for i, (r, nm) in enumerate(zip(ratios, names)):
    ax[0, 0].text(r * 1.1, i, "%.1f" % r, va="center", fontsize=8)

# (B) 四份粗档叠加（只看前 5 μs，同一时基）
for d in grp:
    v = d["v"]
    m = (d["t"] - d["t"][0]) <= 5e-6
    ax[0, 1].plot((d["t"][m] - d["t"][0]) * 1e6, (v[m] - np.median(v)) * 1e3, lw=0.9,
                  label=d["fn"].replace("usr_wf_data", "uwd").replace(".csv", ""))
ax[0, 1].set_xlim(0, 5)
ax[0, 1].set_ylim(-8, 8)
ax[0, 1].set_xlabel("时间 μs")
ax[0, 1].set_ylabel("mV（去中值）")
ax[0, 1].set_title("B  0.5 V/div：信号只在 1 mV 的格子上跳")
ax[0, 1].legend(fontsize=7, ncol=2)
ax[0, 1].grid(alpha=.3, ls=":")

# (C)(D) 两份可用
for a, d, title in ((ax[1, 0], info[3], "C  usr_wf_data (3)：1 s / 100 kSa/s / 10 mV/div"),
                    (ax[1, 1], info[5], "D  usr_wf_data (5)：0.5 s / 10 kSa/s / 10 mV/div")):
    v, t = d["v"], d["t"]
    a.plot((t - t[0]) * 1e3, (v - np.median(v)) * 1e3, lw=0.5, color="#3b7")
    a.set_ylim(-15, 15)
    a.axhline(10, color="r", ls=":", lw=0.9)
    a.axhline(-10, color="r", ls=":", lw=0.9)
    a.set_xlabel("时间 ms")
    a.set_ylabel("mV（去中值）")
    a.set_title(title, fontsize=10)
    a.text(0.99, 0.96, "红线 = ±10 mV\nstd %.3f mV" % ((v - np.median(v)).std() * 1e3),
           transform=a.transAxes, ha="right", va="top", fontsize=8)

fig.tight_layout()
fig.savefig(os.path.join(HERE, "全目录盘点图.png"), dpi=130)

with io.open(os.path.join(HERE, "out_全目录.txt"), "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
print("\n写出 out_全目录.txt / 全目录盘点图.png")

