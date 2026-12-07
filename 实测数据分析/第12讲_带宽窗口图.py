# -*- coding: utf-8 -*-
"""第 12 讲配图：相位裕度 vs 开环穿越频率 —— 延迟把带宽窗口锁死的直接证据。"""
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# ---- 深色主题（与 IDE 主题一致）----
BG = "#16181D"
FG = "#E8E6E1"
GRID = "#3A3D44"
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.facecolor"] = BG
plt.rcParams["axes.facecolor"] = BG
plt.rcParams["savefig.facecolor"] = BG
plt.rcParams["text.color"] = FG
plt.rcParams["axes.labelcolor"] = FG
plt.rcParams["xtick.color"] = FG
plt.rcParams["ytick.color"] = FG

k = 5954.5          # 柔性铰链刚度 N/m
m = 0.040           # 等效质量 kg（估值，待实测）
zeta = 0.05
c = 2 * zeta * np.sqrt(k * m)
f_dist = 0.5        # 轮廓特征频率 Hz
f_res = 61.0        # 机械谐振


def plant(w):
    return k / (k - m * w ** 2 + 1j * c * w)


def pm_at(f_gc, tau_d):
    """穿越频率固定为 f_gc 时，令 |L|=1 所需的增益下，相位裕度。"""
    w = 2 * np.pi * f_gc
    P = plant(w)
    Kp = 1.0 / abs(P)
    phase = np.angle(P) - w * tau_d
    return 180 + np.degrees(phase)


fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.5, 5.2), dpi=140,
                               gridspec_kw={"width_ratios": [1.25, 1]})

f = np.logspace(np.log10(0.05), np.log10(40), 400)

cases = [
    ("现状：延迟 401 ms", 0.4009, "#F09595", "-"),
    ("去掉慢滤波：延迟 114 ms", 0.1142, "#5DCAA5", "-"),
    ("力信号走模拟量：延迟 1 ms", 0.001, "#85B7EB", "--"),
]

for label, tau, col, ls in cases:
    pm = [pm_at(ff, tau) for ff in f]
    ax1.plot(f, pm, color=col, lw=2.0, ls=ls, label=label)
    # 相位裕度 50° 对应的极限穿越频率
    w_lim = np.radians(130.0) / tau
    f_lim = w_lim / (2 * np.pi)
    ax1.plot([f_lim], [50], "o", color=col, ms=9, zorder=5)
    ax1.annotate(f"{f_lim:.2f} Hz", xy=(f_lim, 50), xytext=(f_lim * 1.12, 62),
                 fontsize=9, color=col, fontweight="bold")

ax1.axhline(50, color="#888780", ls=":", lw=1.4)
ax1.text(0.06, 54, "相位裕度 50°（工程底线）", fontsize=9, color="#B4B2A9")
ax1.axhline(0, color="#E24B4A", ls="--", lw=1.2)
ax1.text(0.06, 4, "0° 以下 = 必然振荡", fontsize=9, color="#E24B4A")

ax1.axvspan(f_dist, f_dist * 5, color="#EF9F27", alpha=0.13, lw=0)
ax1.text(f_dist * 1.15, 118, "压住扰动所需带宽\n1.5 ~ 2.5 Hz", fontsize=9,
         color="#EF9F27", fontweight="bold")

ax1.set_xscale("log")
ax1.set_xlim(0.05, 40)
ax1.set_ylim(-60, 140)
ax1.set_xlabel("开环穿越频率 (Hz)")
ax1.set_ylabel("相位裕度 (°)")
ax1.set_title("延迟把可用带宽锁死了", fontsize=12, fontweight="bold")
ax1.grid(alpha=0.28, lw=0.6, which="both")
ax1.legend(fontsize=8.5, loc="lower left")

# 右图：三种延迟下，PM=50° 对应的带宽上限 vs 需要
names = ["现状\n401 ms", "去滤波\n114 ms", "走模拟量\n1 ms"]
taus = [0.4009, 0.1142, 0.001]
lims = [np.radians(130) / tt / (2 * np.pi) for tt in taus]
cols = ["#F09595", "#5DCAA5", "#85B7EB"]
bars = ax2.bar(names, lims, color=cols, width=0.55)
ax2.axhspan(1.5, 2.5, color="#EF9F27", alpha=0.20, lw=0)
ax2.text(2.42, 3.4, "需要的带宽\n1.5~2.5 Hz", fontsize=9.5, color="#EF9F27",
         fontweight="bold", ha="right")
for b, v in zip(bars, lims):
    ax2.text(b.get_x() + b.get_width() / 2, v + 0.25, f"{v:.2f} Hz",
             ha="center", fontsize=10, fontweight="bold", color=FG)
ax2.set_yscale("log")
ax2.set_ylim(0.1, 400)
ax2.set_ylabel("可用带宽上限 (Hz)")
ax2.set_title("只有去掉慢滤波，现状才够用", fontsize=12, fontweight="bold")
ax2.grid(axis="y", alpha=0.28, lw=0.6, which="both")
ax2.tick_params(axis="x", labelsize=9.5)

fig.suptitle("第 12 讲  延迟 → 相位裕度 → 带宽上限：现状 0.90 Hz，压不住 1.5~2.5 Hz 的需求",
             fontsize=13.5, fontweight="bold", y=0.98)
fig.tight_layout(rect=[0, 0, 1, 0.93])
fig.savefig("图7_延迟与带宽窗口.png", bbox_inches="tight", facecolor=BG)
print("已生成 图7_延迟与带宽窗口.png")
for label, tau, _, _ in cases:
    print(f"  {label:28s} 带宽上限 {np.radians(130)/tau/(2*np.pi):8.3f} Hz")
