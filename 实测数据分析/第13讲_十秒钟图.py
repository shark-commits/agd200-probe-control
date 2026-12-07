# -*- coding: utf-8 -*-
"""一张图看懂：它为什么一直在抖。深色主题。"""
import csv
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

BG, FG, GRID = "#16181D", "#E8E6E1", "#3A3D44"
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.facecolor"] = BG
plt.rcParams["axes.facecolor"] = BG
plt.rcParams["savefig.facecolor"] = BG
plt.rcParams["text.color"] = FG
plt.rcParams["axes.labelcolor"] = FG
plt.rcParams["xtick.color"] = FG
plt.rcParams["ytick.color"] = FG

SRC = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData"
r = list(csv.DictReader(open(f"{SRC}/follow_experiment_20260508_195908.csv",
                             encoding="utf-8-sig")))
t = np.array([float(x["时间/s"]) for x in r])
f = np.array([float(x["滤波应变/με"]) for x in r])
s = np.array([int(x["速度指令/counts_s"]) for x in r])

i0, n = 570, 60          # 取 60 拍 ≈ 10 秒，够看清节奏
sl = slice(i0, i0 + n)
tt, ff, ss = t[sl] - t[i0], f[sl], s[sl]

fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7.4), dpi=140, sharex=True,
                               gridspec_kw={"height_ratios": [1.55, 1], "hspace": 0.16})

# ---------- 上：力 ----------
ax1.axhspan(2, 8, color="#1D9E75", alpha=0.20, lw=0, zorder=0)
ax1.axhline(5, color="#5DCAA5", ls="--", lw=1.0, alpha=0.75, zorder=1)
ax1.text(0.12, 5.55, "目标 5 με", fontsize=9.5, color="#5DCAA5")

ax1.plot(tt, ff, color="#85B7EB", lw=2.0, marker="o", ms=3.4,
         mfc="#16181D", mew=1.2, zorder=3, label="它读到的力")

ax1.fill_between(tt, -2, 12, where=((ff < 2) | (ff > 8)), color="#E24B4A",
                 alpha=0.16, lw=0, zorder=0)

ax1.set_ylim(-2, 12.5)
ax1.set_ylabel("力（微应变 με）")
ax1.set_title("上面是「它读到多大的力」　绿带 = 合格区间 2~8，红底 = 出界",
              fontsize=12.5, fontweight="bold", pad=10)
ax1.grid(alpha=0.22, lw=0.5)
ax1.legend(fontsize=10, loc="upper right")

# ---------- 下：它怎么动 ----------
colors = ["#888780" if v == 0 else ("#0F6E56" if v > 0 else "#A32D2D") for v in ss]
ax2.bar(tt, ss, width=0.13, color=colors)
ax2.axhline(0, color="#888780", lw=1.0)
ax2.set_ylim(-190, 220)
ax2.set_xlabel("时间（秒）")
ax2.set_ylabel("速度指令")
ax2.set_title("下面是「它怎么动」　向下=压（绿）　向上=抬（红）　零=别动（灰）",
              fontsize=12.5, fontweight="bold", pad=10)
ax2.grid(axis="y", alpha=0.22, lw=0.5)

ax1.text(0.008, -0.20, "每根柱子就是一拍（173 毫秒）。它一会儿压、一会儿抬，中间夹着几拍不动。",
         transform=ax1.transAxes, fontsize=10, color="#B4B2A9")

fig.suptitle("它就是在这个节奏里「摸-想-动」：抖，是因为 173 毫秒才摸一次",
             fontsize=14, fontweight="bold", y=0.985)
fig.savefig("图8_十秒钟它在干什么.png", bbox_inches="tight", facecolor=BG)

out = int(((ff < 2) | (ff > 8)).sum())
print(f"窗口：t={t[i0]:.1f}~{t[i0+n-1]:.1f}s（{n} 拍，{(t[i0+n-1]-t[i0]):.1f} 秒）")
print(f"出界 {out}/{n} 拍 = {out/n*100:.0f}%")
print(f"压(>0) {int((ss>0).sum())} 拍　抬(<0) {int((ss<0).sum())} 拍　不动(=0) {int((ss==0).sum())} 拍")
print("力范围 %.2f ~ %.2f με" % (ff.min(), ff.max()))
