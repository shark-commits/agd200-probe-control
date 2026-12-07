# -*- coding: utf-8 -*-
"""补充两张核心图：保持率-容差曲线、出带回带时长。"""
import glob
import os
import csv
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

SRC = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData"
LOW, HIGH, TGT = 2.0, 8.0, 5.0

ds = []
for f in sorted(glob.glob(os.path.join(SRC, "*.csv"))):
    rows = list(csv.DictReader(open(f, encoding="utf-8-sig")))
    filt = np.array([float(r["滤波应变/με"]) for r in rows])
    raw = np.array([float(r["微应变/με"]) for r in rows])
    t = np.array([float(r["时间/s"]) for r in rows])
    if len(filt) < 100 or np.abs(raw).max() > 1000:
        continue
    ds.append((os.path.basename(f)[-10:-4], t, filt))

# ============================================================
# 图5：保持率 vs 容差
# ============================================================
tols = np.linspace(0.2, 8, 79)
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 4.8), dpi=140,
                               gridspec_kw={"width_ratios": [1.35, 1]})

for n, t, v in ds:
    y = [(np.abs(v - TGT) <= tl).mean() * 100 for tl in tols]
    ax1.plot(tols, y, lw=1.1, alpha=0.55, label=n[-6:])
mean_y = [np.mean([(np.abs(v - TGT) <= tl).mean() * 100 for _, _, v in ds]) for tl in tols]
ax1.plot(tols, mean_y, color="#A32D2D", lw=2.8, label="5 次平均", zorder=5)

ax1.axvline(3.0, color="#1D9E75", ls="--", lw=1.6)
ax1.plot([3.0], [np.interp(3.0, tols, mean_y)], "o", color="#1D9E75", ms=9, zorder=6)
ax1.annotate(f"现行指标 ±3 με\n保持率 {np.interp(3.0,tols,mean_y):.0f}%",
             xy=(3.0, np.interp(3.0, tols, mean_y)), xytext=(4.1, 32),
             fontsize=10, fontweight="bold", color="#0F6E56",
             arrowprops=dict(arrowstyle="->", color="#0F6E56", lw=1.5))
ax1.plot([1.0], [np.interp(1.0, tols, mean_y)], "o", color="#BA7517", ms=8, zorder=6)
ax1.annotate(f"若要求 ±1 με\n只有 {np.interp(1.0,tols,mean_y):.0f}%",
             xy=(1.0, np.interp(1.0, tols, mean_y)), xytext=(1.3, 68),
             fontsize=10, fontweight="bold", color="#BA7517",
             arrowprops=dict(arrowstyle="->", color="#BA7517", lw=1.5))
ax1.set_xlabel("允许偏差 ±με（以 5 με 为中心）")
ax1.set_ylabel("保持率 (%)")
ax1.set_title("同一个系统，换个容差就是另一个数", fontsize=11.5, fontweight="bold")
ax1.set_ylim(0, 102)
ax1.grid(alpha=0.25, lw=0.5)
ax1.legend(fontsize=8, loc="lower right", ncol=2)

# 右：应变分布（箱线+散点）
data = [v for _, _, v in ds]
bp = ax2.boxplot(data, vert=True, widths=0.55, patch_artist=True,
                 showfliers=False, tick_labels=[n[-6:] for n, _, _ in ds])
for patch in bp["boxes"]:
    patch.set_facecolor("#CFE0F0")
    patch.set_edgecolor("#185FA5")
for med in bp["medians"]:
    med.set_color("#A32D2D")
    med.set_linewidth(2)
for i, v in enumerate(data):
    ax2.scatter(np.random.default_rng(i).normal(i + 1, 0.045, len(v)),
                v, s=1.2, color="#185FA5", alpha=0.10, zorder=1)
ax2.axhspan(LOW, HIGH, color="#1D9E75", alpha=0.13, lw=0, zorder=0)
ax2.axhline(TGT, color="#1D9E75", ls="--", lw=1.2, zorder=0)
ax2.set_ylabel("滤波应变 (με)")
ax2.set_title("各次实验的应变分布（绿带=目标 2~8 με）", fontsize=11.5, fontweight="bold")
ax2.grid(axis="y", alpha=0.25, lw=0.5)
ax2.set_ylim(-4, 16)
plt.setp(ax2.get_xticklabels(), fontsize=9)

fig.suptitle("图 5  保持率这个指标取决于你怎么定义容差——必须先定容差，再谈百分比",
             fontsize=13, fontweight="bold", y=1.0)
fig.tight_layout(rect=[0, 0, 1, 0.94])
fig.savefig("图5_保持率与容差.png", bbox_inches="tight", facecolor="white")
plt.close(fig)

# ============================================================
# 图6：出带→回带时长
# ============================================================
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.3), dpi=140)

allruns, per = [], []
for n, t, v in ds:
    inb = (v >= LOW) & (v <= HIGH)
    runs, start = [], None
    for i, val in enumerate(inb):
        if not val and start is None:
            start = t[i]
        elif val and start is not None:
            runs.append(t[i] - start)
            start = None
    if runs:
        allruns += runs
        per.append((n[-6:], len(runs), np.median(runs)))
a = np.array(allruns)

ax1.hist(a, bins=np.arange(0, 6.2, 0.2), color="#185FA5",
         edgecolor="#0C447C", linewidth=0.5)
ax1.axvline(np.median(a), color="#1D9E75", lw=2,
            label=f"中位 {np.median(a):.2f} s")
ax1.axvline(np.percentile(a, 90), color="#A32D2D", ls="--", lw=1.5,
            label=f"P90 {np.percentile(a,90):.2f} s")
ax1.set_xlabel("从出带（偏离 >8 或 <2 με）到重新回到带内的时长 (s)")
ax1.set_ylabel("次数")
ax1.set_title(f"共 {len(a)} 次出带：中位 {np.median(a):.2f} s", fontsize=11.5, fontweight="bold")
ax1.legend(fontsize=9)
ax1.grid(axis="y", alpha=0.22, lw=0.5)

ax2.barh(range(len(per)), [p[2] for p in per], color="#185FA5", height=0.6)
ax2.set_yticks(range(len(per)))
ax2.set_yticklabels([f"{p[0]}（{p[1]}次）" for p in per], fontsize=9)
ax2.set_xlabel("回带时长中位 (s)")
ax2.set_xlim(0, 2.0)
for i, p in enumerate(per):
    ax2.text(p[2] + 0.04, i, f"{p[2]:.2f}", va="center", fontsize=9)
ax2.invert_yaxis()
ax2.grid(axis="x", alpha=0.22, lw=0.5)
ax2.set_title("各次实验的回带速度", fontsize=11.5, fontweight="bold")

fig.suptitle("图 6  偏离一次平均要 1.2 秒才拉回来——这 1.2 秒里轮廓已经走过去一截",
             fontsize=13, fontweight="bold", y=1.0)
fig.tight_layout(rect=[0, 0, 1, 0.93])
fig.savefig("图6_回带时长.png", bbox_inches="tight", facecolor="white")
plt.close(fig)

print(f"图5、图6 已生成")
print(f"回带时长：{len(a)} 次，中位 {np.median(a):.2f}s，P90 {np.percentile(a,90):.2f}s，最长 {a.max():.2f}s")
for tol in [1.0, 2.0, 3.0, 4.0, 5.0]:
    m = np.mean([(np.abs(v - TGT) <= tol).mean() * 100 for _, _, v in ds])
    print(f"  ±{tol:.0f} με → 保持率 {m:.1f}%")
