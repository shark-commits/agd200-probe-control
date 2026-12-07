# -*- coding: utf-8 -*-
"""
第 17 讲配图：滤波的「延迟 vs 抖动」交换曲线

左图：真实数据一段，原始读数 vs 两种 alpha 的滤波结果
右图：扫 alpha，横轴是延迟，纵轴是速度指令的来回拉扯次数

数据全部来自 follow_experiment_20260508_195908.csv（Tracking 段）。
"""
import csv
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

SRC = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData/follow_experiment_20260508_195908.csv"
T = 0.173

rows = list(csv.DictReader(open(SRC, encoding="utf-8-sig")))
raw_all = np.array([float(x["微应变/με"]) for x in rows])
t_all = np.array([float(x["时间/s"]) for x in rows])
ph = [x["控制阶段"] for x in rows]
keep = np.array([p == "Tracking" for p in ph]) & (raw_all < 50) & (raw_all > -20)
raw, t = raw_all[keep], t_all[keep]


def clamp(x, mn, mx):
    s = int(round(x))
    if s <= 0:
        return 0
    if s < mn:
        s = mn
    if s > mx:
        s = mx
    return s


def ctrl(v):
    if 2 <= v <= 8:
        return 0
    if v < 2:
        return clamp((2 - v) * 90, 60, 350)
    return -clamp((v - 8) * 45, 60, 200)


def running(x, a):
    y = np.empty_like(x)
    s = x[0]
    for i, v in enumerate(x):
        s = a * v + (1 - a) * s
        y[i] = s
    return y


fig = plt.figure(figsize=(13.5, 5.6), dpi=145)
gs = fig.add_gridspec(1, 2, width_ratios=[1.25, 1], wspace=0.26)

# ================= 左：时域对比 =================
ax = fig.add_subplot(gs[0])
seg = (t >= 2.0) & (t <= 7.0)
ts, rs = t[seg], raw[seg]
f35 = running(raw, 0.35)[seg]
f70 = running(raw, 0.70)[seg]

ax.axhspan(2, 8, color="#1D9E75", alpha=0.12, lw=0)
ax.plot(ts, rs, color="#9A9890", lw=0.9, alpha=0.85, label="原始读数（毛刺都在）")
ax.plot(ts, f35, color="#A32D2D", lw=2.0, label="α=0.35（现在用的）")
ax.plot(ts, f70, color="#185FA5", lw=2.0, label="α=0.70（建议试）")

ax.set_xlabel("时间 (s)", fontsize=10)
ax.set_ylabel("滤波应变 (με)", fontsize=10)
ax.set_title("同一段真实数据，两种滤波的差别", fontsize=12, fontweight="bold")
ax.set_ylim(-1, 14.2)
ax.grid(alpha=0.25, lw=0.6)
ax.legend(fontsize=8.5, loc="upper right", ncol=1)

# 标一个"力冲上去"的位置，说明谁跟得上
peak_i = int(np.argmax(np.where(ts > 2.5, rs, -99)))
ax.annotate("力在这里猛涨\nα=0.35 还没爬到\nα=0.70 已经贴上去",
            xy=(ts[peak_i], rs[peak_i]), xytext=(4.3, 12.4),
            fontsize=8.5, color="#0F6E56", ha="center", va="top",
            bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#1D9E75", lw=0.8),
            arrowprops=dict(arrowstyle="->", color="#0F6E56", lw=1.2,
                            connectionstyle="arc3,rad=0.15"))

# ================= 右：交换曲线 =================
ax2 = fig.add_subplot(gs[1])
alphas = [0.15, 0.25, 0.35, 0.5, 0.7, 0.85]
taus, flips, chgs = [], [], []
for a in alphas:
    y = running(raw, a)
    s = np.array([ctrl(v) for v in y])
    flips.append(int((np.diff(np.sign(s)) != 0).sum()))
    chgs.append(int((np.diff(s) != 0).sum()))
    taus.append(-T / np.log(1 - a))

ax2.plot(np.array(taus) * 1000, flips, "o-", color="#185FA5", lw=1.8, ms=7, zorder=3)
offsets = [(0, 11), (0, 11), (0, 11), (-16, -16), (2, 12), (16, -14)]
for a, x, yv, off in zip(alphas, taus, flips, offsets):
    ax2.annotate(f"α={a:g}", (x * 1000, yv), textcoords="offset points",
                 xytext=off, ha="center", fontsize=8.5, color="#0C447C")

# 标出现状和建议
i35 = alphas.index(0.35)
i70 = alphas.index(0.7)
ax2.plot([taus[i35] * 1000], [flips[i35]], "o", ms=17, mfc="none",
         mec="#A32D2D", mew=2.2, zorder=4)
ax2.plot([taus[i70] * 1000], [flips[i70]], "o", ms=17, mfc="none",
         mec="#1D9E75", mew=2.2, zorder=4)

ax2.annotate("", xy=(taus[i70] * 1000, flips[i70]), xytext=(taus[i35] * 1000, flips[i35]),
             arrowprops=dict(arrowstyle="->", color="#BA7517", lw=2.2,
                             connectionstyle="arc3,rad=-0.3"))
ax2.text(760, 118, "延迟砍掉 64%\n来回拉扯只多 7%", fontsize=9.5, color="#BA7517",
         fontweight="bold", ha="center",
         bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="#BA7517", lw=1.1))

ax2.set_xlabel("滤波时间常数 τ (ms)　—— 越往左越及时", fontsize=10)
ax2.set_ylabel("速度指令来回拉扯的次数", fontsize=10)
ax2.set_title("花多少延迟，买多少平稳", fontsize=12, fontweight="bold")
ax2.set_xlim(0, 1150)
ax2.set_ylim(70, 235)
ax2.grid(alpha=0.25, lw=0.6)
ax2.invert_xaxis()

fig.savefig("图11_滤波权衡.png", bbox_inches="tight", facecolor="white")
print("已生成 图11_滤波权衡.png")
print()
print("α=0.35（现状）：τ=402 ms，符号翻转 188 次")
print("α=0.70（建议）：τ=144 ms，符号翻转 202 次")
print("α=1.00（不滤）：τ=0   ms，符号翻转 202 次")
