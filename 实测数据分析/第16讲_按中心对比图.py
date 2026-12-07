# -*- coding: utf-8 -*-
"""
第 16 讲配图：老控制律 vs 「误差按中心算」

两张图：
  上：速度指令 随 应变 怎么变（两条线）
  下：同一时刻两条线的差（新 - 老）

数据全部由 Form1.cs 的常数直接算，没有估计值。
"""
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

LO, HI, MID = 2.0, 8.0, 5.0
DB = 3.0
G_DOWN, G_UP = 90.0, 45.0
MAX_DOWN, MAX_UP = 350, 200
MIN_SPD = 60


def clamp(x, mn, mx):
    s = int(round(x))
    if s <= 0:
        return 0
    if s < mn:
        s = mn
    if s > mx:
        s = mx
    return s


def old(v):
    if LO <= v <= HI:
        return 0
    if v < LO:
        return clamp((LO - v) * G_DOWN, MIN_SPD, MAX_DOWN)
    return -clamp((v - HI) * G_UP, MIN_SPD, MAX_UP)


def new(v, G=45.0):
    """误差相对中心 5 算；死区只决定「动不动」。"""
    e = v - MID
    if abs(e) <= DB:
        return 0
    if e < 0:
        return clamp(-e * G, MIN_SPD, MAX_DOWN)
    return -clamp(e * G, MIN_SPD, MAX_UP)


x = np.linspace(0, 14, 2801)
y_old = np.array([old(v) for v in x])
y_new = np.array([new(v) for v in x])

fig = plt.figure(figsize=(12, 8), dpi=145)
gs = fig.add_gridspec(2, 1, height_ratios=[2.3, 1], hspace=0.28)

# ---------------- 上：两条曲线 ----------------
ax = fig.add_subplot(gs[0])
ax.axvspan(LO, HI, color="#1D9E75", alpha=0.13, lw=0)
ax.axvline(MID, color="#1D9E75", ls=":", lw=1.2)
ax.text(MID, 355, "目标 5 με", ha="center", va="top", fontsize=9, color="#0F6E56")

ax.plot(x, y_old, color="#A32D2D", lw=2.2, label="老算法：误差从「最近边界」算")
ax.plot(x, y_new, color="#185FA5", lw=2.2, label="新算法：误差从「中心 5」算")
ax.axhline(0, color="#888780", lw=0.9)

# 出带瞬间的对比
ax.annotate("", xy=(8.01, -135), xytext=(8.01, 0),
            arrowprops=dict(arrowstyle="<->", color="#0F6E56", lw=1.6))
ax.plot([8.01], [0], "o", color="#A32D2D", ms=8, zorder=5)
ax.plot([8.01], [-135], "o", color="#185FA5", ms=8, zorder=5)
ax.annotate("刚出带（8.01 με）\n老：0（不动）\n新：−135", xy=(8.01, -67),
            xytext=(9.0, -40), fontsize=9.5, color="#0F6E56", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="#1D9E75", lw=0.9),
            arrowprops=dict(arrowstyle="->", color="#0F6E56", lw=1.3))

# 饱和点
ax.plot([8 + 1.44], [-200], "s", color="#185FA5", ms=7, zorder=5)
ax.annotate("新算法偏离 1.44 με 就满速\n老算法要偏离 4.44 με",
            xy=(8 + 1.44, -200), xytext=(1.0, -215), fontsize=9, color="#185FA5",
            arrowprops=dict(arrowstyle="->", color="#185FA5", lw=1.2))

ax.set_xlabel("滤波应变 (με)", fontsize=10)
ax.set_ylabel("速度指令 (counts/s)", fontsize=10)
ax.set_title("同一条应变，两种算法给出的动作力度", fontsize=12.5, fontweight="bold")
ax.set_ylim(-250, 375)
ax.set_xlim(0, 14)
ax.grid(alpha=0.25, lw=0.6)
ax.legend(fontsize=9.5, loc="lower left")

# ---------------- 下：出力大小之差 ----------------
ax2 = fig.add_subplot(gs[1])
# 用绝对值比"谁更用力"：正数=老算法出力更大，负数=新算法出力更大
eff = np.abs(y_old) - np.abs(y_new)
ax2.fill_between(x, 0, eff, where=(eff < 0), color="#185FA5", alpha=0.55,
                 label="新算法出力更大")
ax2.fill_between(x, 0, eff, where=(eff > 0), color="#A32D2D", alpha=0.55,
                 label="老算法出力更大")
ax2.axhline(0, color="#444", lw=0.9)
ax2.axvspan(LO, HI, color="#1D9E75", alpha=0.13, lw=0)
ax2.set_xlabel("滤波应变 (με)", fontsize=10)
ax2.set_ylabel("|老| − |新|\n(counts/s)", fontsize=9)
ax2.set_title("在 0~14 με 的实际工作范围内，新算法几乎处处更用力",
              fontsize=11, fontweight="bold")
ax2.set_xlim(0, 14)
ax2.grid(alpha=0.25, lw=0.6)
ax2.legend(fontsize=8.5, loc="lower right")

fig.savefig("图10_按中心算对比.png", bbox_inches="tight", facecolor="white")
print("已生成 图10_按中心算对比.png")

# ---------------- 关键数字 ----------------
print()
print("出带瞬间（力刚过 8.011 με，四舍五入后不为 0 的临界点）：")
for d in (0.02, 0.1, 0.5, 1.0, 1.44, 2.0, 4.44):
    o, n = old(8 + d), new(8 + d)
    print(f"  偏离 {d:4.2f} με →  老 {o:5d}   新 {n:5d}   差 {o-n:+5d}")

print()
print("饱和（顶到最大速度）所需偏离：")
print(f"  偏高：老 200/45 = 4.44 με  →  新 200/45 − 3 = 1.44 με   ← 有力得多")
print(f"  偏低：老 350/90 = 3.89 με  →  新 350/45 = 7.78（即应变 -2.78）")
print()
print("但在实际应变范围 0~14 内，新算法两侧都比老算法出力更大：")
for v in (0.5, 1.0, 1.5, 9.0, 10.0, 12.0):
    print(f"  应变 {v:5.1f} →  老 {old(v):5d}   新 {new(v):5d}   出力差 {abs(old(v))-abs(new(v)):+5d}")
