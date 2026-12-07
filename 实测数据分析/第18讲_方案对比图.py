# -*- coding: utf-8 -*-
"""第 18 讲配图：六种改法的保持率对比（闭环仿真）"""
import importlib.util
import glob
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

spec = importlib.util.spec_from_file_location("m", "第18讲_闭环仿真.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

files = sorted(glob.glob(os.path.join(os.path.dirname(m.SRC), "*.csv")))
data = []
for f in files:
    d = m.loads(f)
    if d is not None:
        data.append((d[0], d[1], m.infer_w(d[0], d[1])))

cases = [
    ("现状\n老算法 α=.35", m.ctrl_old, 0.35, "#9A9890"),
    ("只改滤波\nα=.70", m.ctrl_old, 0.70, "#B4B2A9"),
    ("只改控制律\n按中心 ±3", m.make_center(3.0), 0.35, "#185FA5"),
    ("按中心 ±3\n+ α=.70", m.make_center(3.0), 0.70, "#4A87C4"),
    ("按中心 ±2\n+ α=.70", m.make_center(2.0), 0.70, "#1D9E75"),
    ("按中心 ±1.5\n+ α=.70", m.make_center(1.5), 0.70, "#0F6E56"),
]

vals = []
for name, ctrl, a, c in cases:
    tk = tn = 0
    for F, V, w in data:
        _, Ff, _ = m.simulate(ctrl, a, F[0], w)
        tk += ((Ff >= m.LO) & (Ff <= m.HI)).sum()
        tn += len(Ff)
    vals.append(tk / tn * 100)

# 实测基准
real_k = real_n = 0
for F, V, w in data:
    real_k += ((F >= m.LO) & (F <= m.HI)).sum()
    real_n += len(F)
real = real_k / real_n * 100

fig, ax = plt.subplots(figsize=(11.5, 5.2), dpi=145)
x = np.arange(len(cases))
bars = ax.bar(x, vals, width=0.62, color=[c[3] for c in cases],
              edgecolor="white", linewidth=1.2, zorder=3)

for i, v in enumerate(vals):
    ax.text(i, v + 0.9, f"{v:.1f}%", ha="center", fontsize=11, fontweight="bold",
            color="#222")

ax.axhline(real, color="#A32D2D", ls="--", lw=1.8, zorder=4,
           label=f"实测基准 {real:.1f}%（5 份合并）")
ax.axhline(79, color="#BA7517", ls=":", lw=1.5, zorder=4)
ax.text(0.02, 83.5, "橙色点线 = 光调参数能到的上限，约 79%", fontsize=9,
        color="#BA7517", ha="left")

ax.set_xticks(x)
ax.set_xticklabels([c[0] for c in cases], fontsize=9.5)
ax.set_ylabel("带内保持率 (%)", fontsize=11)
ax.set_ylim(55, 89)
ax.set_title("同一批真实扰动下，六种改法能把保持率提到多少", fontsize=13, fontweight="bold")
ax.grid(axis="y", alpha=0.25, lw=0.6, zorder=0)
ax.legend(fontsize=9.5, loc="upper left")

ax.annotate("只改滤波反而降了\n因为增益没跟着重调",
            xy=(1, vals[1]), xytext=(1.55, 60.5), fontsize=9, color="#A32D2D",
            bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#A32D2D", lw=0.9),
            arrowprops=dict(arrowstyle="->", color="#A32D2D", lw=1.3))

fig.tight_layout()
fig.savefig("图12_六种改法对比.png", bbox_inches="tight", facecolor="white")
print("已生成 图12_六种改法对比.png")
print(f"实测基准 {real:.1f}%")
for (n, _, _, _), v in zip(cases, vals):
    print(f"  {n.replace(chr(10),' '):<24}{v:.1f}%")
