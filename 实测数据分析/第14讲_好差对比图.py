# -*- coding: utf-8 -*-
"""同样 10 秒，74% 和 37% 有什么区别。深色主题。"""
import csv
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BG, FG = "#16181D", "#E8E6E1"
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.facecolor"] = BG
plt.rcParams["axes.facecolor"] = BG
plt.rcParams["savefig.facecolor"] = BG
plt.rcParams["text.color"] = FG
plt.rcParams["axes.labelcolor"] = FG
plt.rcParams["xtick.color"] = FG
plt.rcParams["ytick.color"] = FG

BASE = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData"
CASES = [
    ("follow_experiment_20260508_195908.csv", "保持率 74%  那份", "#5DCAA5", 570),
    ("follow_experiment_20260508_192805.csv", "保持率 37%  那份", "#F09595", 330),
]
N = 60

fig, axes = plt.subplots(2, 2, figsize=(13.2, 7.6), dpi=140, sharex="row",
                         gridspec_kw={"height_ratios": [1.5, 1], "hspace": 0.30,
                                      "wspace": 0.16})

for col, (fname, label, colr, i0) in enumerate(CASES):
    r = list(csv.DictReader(open(f"{BASE}/{fname}", encoding="utf-8-sig")))
    t = np.array([float(x["时间/s"]) for x in r])
    f = np.array([float(x["滤波应变/με"]) for x in r])
    s = np.array([int(x["速度指令/counts_s"]) for x in r])

    sl = slice(i0, i0 + N)
    tt = t[sl] - t[i0]
    ff, ss = f[sl], s[sl]
    keep = ((ff >= 2) & (ff <= 8)).mean() * 100

    ax1, ax2 = axes[0][col], axes[1][col]

    ax1.axhspan(2, 8, color="#1D9E75", alpha=0.20, lw=0)
    ax1.axhline(5, color="#5DCAA5", ls="--", lw=0.9, alpha=0.7)
    ax1.plot(tt, ff, color=colr, lw=2.0, marker="o", ms=3.2,
             mfc=BG, mew=1.1, zorder=3)
    ax1.fill_between(tt, -3, 17, where=((ff < 2) | (ff > 8)),
                     color="#E24B4A", alpha=0.16, lw=0)
    ax1.set_ylim(-3, 17)
    ax1.set_title(f"{label}　这 10 秒在带内 {keep:.0f}%",
                  fontsize=12, fontweight="bold", color=colr, pad=8)
    ax1.grid(alpha=0.20, lw=0.5)
    if col == 0:
        ax1.set_ylabel("力（με）")

    cols = ["#888780" if v == 0 else ("#0F6E56" if v > 0 else "#A32D2D") for v in ss]
    ax2.bar(tt, ss, width=0.13, color=cols)
    ax2.axhline(0, color="#888780", lw=1.0)
    ax2.set_ylim(-190, 230)
    ax2.set_xlabel("时间（秒）")
    ax2.grid(axis="y", alpha=0.20, lw=0.5)
    ax2.text(0.97, 0.93, f"压{(ss>0).sum()}　抬{(ss<0).sum()}　停{(ss==0).sum()}",
             transform=ax2.transAxes, ha="right", va="top", fontsize=10, color="#D3D1C7")
    if col == 0:
        ax2.set_ylabel("速度指令")

fig.suptitle("同样的 10 秒：左边「敢停」，右边「停不下来」",
             fontsize=14.5, fontweight="bold", y=0.985)
fig.savefig("图9_好与差对比.png", bbox_inches="tight", facecolor=BG)
print("已生成 图9_好与差对比.png")
