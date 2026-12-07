# -*- coding: utf-8 -*-
"""
对学长留下的 6 份闭环跟随实测数据做定量分析。

数据来源：控制资料/controller/bin/Debug/net10.0-windows/ExperimentData/*.csv
由 Form1.cs -> RecordExperimentData() 每控制周期写一行。

输出：
  图1_实测时序总览.png     六次实验的应变-位置-速度三联图
  图2_控制周期实测.png     实际周期分布 vs 代码标称 100ms
  图3_错帧事故.png         单帧 Modbus 错帧引发的 5.6 秒失效链
  图4_死区行为.png         速度指令分布与进出死区频次
"""
import glob
import os
import csv
import statistics as st
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

SRC = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData"
OUT = "."


def load(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    d = {
        "t": np.array([float(r["时间/s"]) for r in rows]),
        "raw": np.array([float(r["微应变/με"]) for r in rows]),
        "filt": np.array([float(r["滤波应变/με"]) for r in rows]),
        "pos": np.array([int(r["Z向位置原始/counts"]) for r in rows]),
        "spd": np.array([int(r["速度指令/counts_s"]) for r in rows]),
        "ph": [r["控制阶段"] for r in rows],
    }
    return d


def clean(d):
    """剔除明显错帧：|应变| 超过 1000 με 视为无效（真实量程只有几十 με）"""
    bad = np.abs(d["raw"]) > 1000
    n = len(bad) - (~bad).sum()
    if n == 0:
        return d, 0
    keep = ~bad
    return {k: (v[keep] if isinstance(v, np.ndarray) else [x for x, k2 in zip(v, keep) if k2])
            for k, v in d.items()}, n


files = sorted(glob.glob(os.path.join(SRC, "*.csv")))
datas = []
for f in files:
    d = load(f)
    dc, nbad = clean(d)
    datas.append((os.path.basename(f)[-19:-4], d, dc, nbad))

LOW, HIGH = 2.0, 8.0

# ============================================================
# 图1：六次实验总览（应变 + 死区 + 位置 + 速度）
# ============================================================
fig, axes = plt.subplots(3, 2, figsize=(14, 9), dpi=140)
axes = axes.ravel()
for ax, (name, d, dc, nbad) in zip(axes, datas):
    inband = ((dc["filt"] >= LOW) & (dc["filt"] <= HIGH)).mean() * 100
    ax.axhspan(LOW, HIGH, color="#1D9E75", alpha=0.13, lw=0, label="目标带 2~8 με")
    ax.plot(dc["t"], dc["raw"], color="#B4B2A9", lw=0.7, alpha=0.75, label="原始应变")
    ax.plot(dc["t"], dc["filt"], color="#185FA5", lw=1.5, label="滤波应变")
    ax.plot(dc["t"], dc["spd"] / 50.0, color="#A32D2D", lw=0.7, alpha=0.55, label="速度/50")
    ax.set_ylim(-12, 22)
    ax.set_title(f"{name}   带内 {inband:.0f}%" + (f"  含 {nbad} 个错帧" if nbad else ""),
                 fontsize=10.5, fontweight="bold")
    ax.set_xlabel("时间 (s)")
    ax.set_ylabel("με")
    ax.grid(alpha=0.22, lw=0.5)
    ax.legend(fontsize=7, loc="upper right", ncol=2)
fig.suptitle("图 1  六次闭环跟随实测：应变在 2~8 με 目标带内的占比（绿带为目标带）",
             fontsize=13, fontweight="bold", y=0.995)
fig.tight_layout(rect=[0, 0, 1, 0.965])
fig.savefig(os.path.join(OUT, "图1_实测时序总览.png"), bbox_inches="tight", facecolor="white")
plt.close(fig)

# ============================================================
# 图2：实际控制周期
# ============================================================
all_dt = []
for _, d, _, _ in datas:
    dt = np.diff(d["t"])
    dt = dt[(dt > 0) & (dt < 2)] * 1000
    all_dt.append(dt)
cat = np.concatenate(all_dt)

fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.6), dpi=140,
                               gridspec_kw={"width_ratios": [1.25, 1]})
bins = np.arange(100, 260, 5)
ax1.hist(cat, bins=bins, color="#185FA5", edgecolor="#0C447C", linewidth=0.4)
ax1.axvline(100, color="#A32D2D", ls="--", lw=1.8, label="代码标称 100 ms（10 Hz）")
ax1.axvline(np.median(cat), color="#1D9E75", ls="-", lw=1.8,
            label=f"实测中位 {np.median(cat):.0f} ms（{1000/np.median(cat):.1f} Hz）")
ax1.set_xlabel("相邻两次控制的实际间隔 (ms)")
ax1.set_ylabel("出现次数")
ax1.set_title("实测控制周期分布", fontsize=11.5, fontweight="bold")
ax1.legend(fontsize=9)
ax1.grid(axis="y", alpha=0.22, lw=0.5)

labels = [n for n, _, _, _ in datas]
meds = [np.median(dt) for dt in all_dt]
ax2.barh(range(len(labels)), meds, color="#185FA5", height=0.6)
ax2.axvline(100, color="#A32D2D", ls="--", lw=1.6)
ax2.set_yticks(range(len(labels)))
ax2.set_yticklabels(labels, fontsize=8.5)
ax2.set_xlabel("中位周期 (ms)")
ax2.set_title("各次实验的周期一致性", fontsize=11.5, fontweight="bold")
ax2.set_xlim(0, 220)
for i, v in enumerate(meds):
    ax2.text(v + 3, i, f"{v:.0f}", va="center", fontsize=8.5)
ax2.grid(axis="x", alpha=0.22, lw=0.5)
ax2.invert_yaxis()

fig.suptitle("图 2  控制周期：代码里写的 100 ms，实测 173 ms（慢 73%）",
             fontsize=13, fontweight="bold", y=1.0)
fig.tight_layout(rect=[0, 0, 1, 0.94])
fig.savefig(os.path.join(OUT, "图2_控制周期实测.png"), bbox_inches="tight", facecolor="white")
plt.close(fig)

# ============================================================
# 图3：错帧事故
# ============================================================
bad_name, bad_d = "follow_experiment_20260508_194305", datas[3][1]
seg = slice(0, min(75, len(bad_d["t"])))
t = bad_d["t"][seg]

fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 6.6), dpi=140, sharex=True,
                               gridspec_kw={"height_ratios": [1.4, 1]})
ax1.semilogy(t, np.abs(bad_d["filt"][seg]) + 1e-3, color="#185FA5", lw=1.8,
             label="滤波应变 |值|（对数轴）")
ax1.axhline(HIGH, color="#1D9E75", ls="--", lw=1.2, label="目标上限 8 με")
ax1.axvline(2.787, color="#A32D2D", ls=":", lw=1.6)
ax1.annotate("单帧 Modbus 错帧\n读出 2,261,530 με",
             xy=(2.787, 2.26e6), xytext=(6.2, 3.0e5), fontsize=9.5,
             color="#A32D2D", fontweight="bold",
             arrowprops=dict(arrowstyle="->", color="#A32D2D", lw=1.4))
ax1.annotate("低通滤波 α=0.35，每拍只衰减 35%\n要 30 拍（≈5.6 秒）才降回正常",
             xy=(7.5, 60), xytext=(8.8, 400), fontsize=9, color="#0F6E56",
             arrowprops=dict(arrowstyle="->", color="#0F6E56", lw=1.2))
ax1.set_ylabel("|应变| (με，对数)")
ax1.set_title("图 3  单帧通讯错帧 → 满速 -200 退让 5 秒 → 机构被错误退让 1057 counts",
              fontsize=12.5, fontweight="bold")
ax1.legend(fontsize=9, loc="lower left")
ax1.grid(alpha=0.25, lw=0.5, which="both")

ax2.plot(t, bad_d["pos"][seg], color="#BA7517", lw=1.8, label="Z 向位置 (counts)")
ax2.axvline(2.787, color="#A32D2D", ls=":", lw=1.6)
ax2.set_xlabel("时间 (s)")
ax2.set_ylabel("counts")
ax2.grid(alpha=0.25, lw=0.5)
ax2b = ax2.twinx()
ax2b.step(t, bad_d["spd"][seg], color="#A32D2D", lw=1.0, alpha=0.6,
          where="post", label="速度指令")
ax2b.set_ylabel("速度指令 (counts/s)", color="#A32D2D")
ax2b.set_ylim(-260, 200)
h1, l1 = ax2.get_legend_handles_labels()
h2, l2 = ax2b.get_legend_handles_labels()
ax2.legend(h1 + h2, l1 + l2, fontsize=9, loc="lower right")
fig.tight_layout()
fig.savefig(os.path.join(OUT, "图3_错帧事故.png"), bbox_inches="tight", facecolor="white")
plt.close(fig)

# ============================================================
# 图4：死区行为
# ============================================================
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.4), dpi=140)

allspd = np.concatenate([dc["spd"] for _, _, dc, _ in datas if len(dc["spd"]) > 100])
vals, cnts = np.unique(allspd, return_counts=True)
zero_share = cnts[vals == 0].sum() / cnts.sum() * 100 if (vals == 0).any() else 0
n_up = cnts[vals == -60].sum()
n_dn = cnts[vals == 60].sum()
colors = ["#B4B2A9" if v == 0 else ("#A32D2D" if v < 0 else "#185FA5") for v in vals]
ax1.bar(vals, cnts, width=12, color=colors)
ax1.set_xlabel("速度指令 (counts/s)　　灰=停（带内）　蓝=向下补偿　红=向上退让")
ax1.set_ylabel("出现次数")
ax1.set_yscale("log")
ax1.set_title(f"停 {zero_share:.0f}%｜退让 -60 共 {n_up} 次｜补偿 +60 共 {n_dn} 次",
              fontsize=11.5, fontweight="bold")
ax1.annotate(f"±60 是最小速度档\n绝大多数补偿都在这一档轻推",
             xy=(60, n_dn), xytext=(-150, 2500), fontsize=8.5, color="#0F6E56",
             arrowprops=dict(arrowstyle="->", color="#0F6E56", lw=1.2))
ax1.annotate(f"满速 -200 只 {cnts[vals==-200].sum() if (vals==-200).any() else 0} 次\n极端偏离才用",
             xy=(-200, 70), xytext=(-230, 400), fontsize=8.5, color="#A32D2D",
             arrowprops=dict(arrowstyle="->", color="#A32D2D", lw=1.2))
ax1.grid(axis="y", alpha=0.22, lw=0.5, which="both")

sizes = np.array([len(dc["spd"]) for _, _, dc, _ in datas if len(dc["spd"]) > 100], float)
inb = np.array([((dc["filt"] >= LOW) & (dc["filt"] <= HIGH)).mean() * 100
                for _, _, dc, _ in datas if len(dc["filt"]) > 100])
names = [n for n, _, dc, _ in datas if len(dc["filt"]) > 100]
ax2.scatter(sizes, inb, s=90, c="#185FA5", zorder=3)
for n, x, y in zip(names, sizes, inb):
    ax2.annotate(n[-6:], (x, y), textcoords="offset points", xytext=(6, 5), fontsize=8)
ax2.axhline(inb.mean(), color="#1D9E75", ls="--", lw=1.4,
            label=f"平均 {inb.mean():.1f}%")
ax2.set_xlabel("样本数")
ax2.set_ylabel("带内占比 (%)")
ax2.set_ylim(0, 100)
ax2.set_title("五次有效实验的带内保持率", fontsize=11.5, fontweight="bold")
ax2.legend(fontsize=9)
ax2.grid(alpha=0.25, lw=0.5)

fig.suptitle("图 4  死区控制的实际行为：六成时间在停，补偿以最小速度轻推为主",
             fontsize=13, fontweight="bold", y=1.0)
fig.tight_layout(rect=[0, 0, 1, 0.93])
fig.savefig(os.path.join(OUT, "图4_死区行为.png"), bbox_inches="tight", facecolor="white")
plt.close(fig)

# ============================================================
# 控制台汇总
# ============================================================
print("=" * 96)
print(f"{'实验':18s}{'样本':>6}{'时长s':>8}{'周期ms':>8}{'带内%':>8}"
      f"{'应变均值':>9}{'应变SD':>8}{'行程ct':>8}{'启停切换':>9}{'错帧':>6}")
print("-" * 96)
for name, d, dc, nbad in datas:
    dt = np.diff(d["t"])
    dt = dt[(dt > 0) & (dt < 2)] * 1000
    valid = len(dc["t"]) > 50 and np.abs(dc["raw"]).max() < 1000
    inb = ((dc["filt"] >= LOW) & (dc["filt"] <= HIGH)).mean() * 100
    sw = int(((dc["spd"] == 0)[1:] != (dc["spd"] == 0)[:-1]).sum())
    tag = "" if valid else "  ← 有效样本太少，不参与统计"
    print(f"{name:18s}{len(d['t']):6d}{d['t'][-1]:8.1f}{np.median(dt):8.0f}{inb:8.1f}"
          f"{dc['filt'].mean():9.2f}{dc['filt'].std():8.2f}"
          f"{dc['pos'].max()-dc['pos'].min():8d}{sw:9d}{nbad:6d}{tag}")

print("-" * 96)
print(f"合并周期：中位 {np.median(cat):.0f} ms，均值 {cat.mean():.0f} ms，"
      f"P95 {np.percentile(cat,95):.0f} ms，最大 {cat.max():.0f} ms")
print(f"标称 100 ms → 实际 {np.median(cat):.0f} ms，慢了 {np.median(cat)/100:.2f} 倍；"
      f"等效 {1000/np.median(cat):.1f} Hz（标称 10 Hz）")
valid_inb = [((dc["filt"] >= LOW) & (dc["filt"] <= HIGH)).mean() * 100
             for _, _, dc, _ in datas if len(dc["filt"]) > 100 and np.abs(dc["raw"]).max() < 1000]
print(f"带内保持率（5 次有效）：{min(valid_inb):.1f}% ~ {max(valid_inb):.1f}%，平均 {np.mean(valid_inb):.1f}%")
print(f"停（速度=0）时间占比：{zero_share:.1f}%")
print("=" * 96)
