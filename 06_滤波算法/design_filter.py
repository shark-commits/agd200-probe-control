# -*- coding: utf-8 -*-
"""滤波算法设计用的数据核算。

输入：示波器导出的 1 s / 100 kSa/s 实测应变波形（XL2102A 50 档、2 V 桥压、10 Hz 低通档）。
输出：`out_核算.txt`（全部数字）+ `滤波设计图.png`（四联图）。

只做三件事：
  1. 看清进 ADC 之前的噪声到底剩多少（含 10 μs 尖峰经过 AGD200 1 kHz 模拟带宽后还剩多少）
  2. 算清各种候选滤波器的延迟，换算成 150 Hz 处的相位
  3. 算清量化台阶在 2 V / 4 V 桥压下各折多少 mN
"""
import io
import os

import numpy as np
from scipy import signal

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "示波器数据", "usr_wf_data (3).csv")
FS = 100_000.0          # 示波器采样率
MV_PER_UE = 5.0         # XL2102A 50 档 @2 V
LSB_AGD = 24.0 / 4096   # AGD200 模拟输入 12 bit / ±12 V
F_LOOP = 150.0          # 力环期望带宽（保守取 150 Hz）

lines = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    lines.append(s)


# ---------------------------------------------------------------- 读数据
def load(path):
    t, v = [], []
    with io.open(path, "r", encoding="utf-8", errors="replace") as f:
        for i, row in enumerate(f):
            if i < 12:
                continue
            p = row.strip().split(",")
            if len(p) < 2:
                continue
            try:
                t.append(float(p[0]))
                v.append(float(p[1]))
            except ValueError:
                continue
    return np.array(t), np.array(v)


t, x = load(SRC)
x = x - np.median(x)
say("=" * 72)
say("一、原始波形（示波器侧，100 kSa/s，XL2102A 10 Hz 低通档）")
say("=" * 72)
say("  点数 %d   时长 %.3f s   采样率 %.0f Hz" % (len(x), t[-1] - t[0], FS))
say("  std %.4f mV   Vpp %.2f mV   p1-p99 %.3f mV"
    % (x.std() * 1e3, np.ptp(x) * 1e3, (np.percentile(x, 99) - np.percentile(x, 1)) * 1e3))
say("  折应变 std %.3f με" % (x.std() * 1e3 / MV_PER_UE))

# 漂移
p = np.polyfit(t, x, 1)
say("  1 s 线性漂移 %.3f mV/s（%.3f με/s）" % (p[0] * 1e3, p[0] * 1e3 / MV_PER_UE))
seg = np.array_split(x, 5)
say("  五段均值 %s mV，波动 %.3f mV"
    % (" / ".join("%.3f" % (s.mean() * 1e3) for s in seg),
       (max(s.mean() for s in seg) - min(s.mean() for s in seg)) * 1e3))

# ---------------------------------------------------------------- 尖峰
say("")
say("=" * 72)
say("二、尖峰（孤立野值）")
say("=" * 72)
med = signal.medfilt(x, 201)          # 2 ms 滑动中值当“真值”
dev = x - med
thr = 10e-3
hit = np.where(np.abs(dev) > thr)[0]
say("  偏离 2 ms 中值 >10 mV 的点：%d 个（%.3f%%）" % (len(hit), 100.0 * len(hit) / len(x)))
amp = dev[hit] * 1e3
if len(hit):
    say("  幅度 %.1f ~ %.1f mV（中位 %.1f），折应变 %.1f ~ %.1f με"
        % (np.abs(amp).min(), np.abs(amp).max(), np.median(np.abs(amp)),
           np.abs(amp).min() / MV_PER_UE, np.abs(amp).max() / MV_PER_UE))
    # 簇宽：连续的命中点算一簇
    runs, cur = [], 1
    for g in np.diff(hit):
        if g == 1:
            cur += 1
        else:
            runs.append(cur)
            cur = 1
    runs.append(cur)
    say("  分成 %d 簇，每簇宽度 %s 点（即 %s μs）"
        % (len(runs), "1" if max(runs) == 1 else "%d 以内" % max(runs),
           "10" if max(runs) == 1 else "%.0f 以内" % (max(runs) * 1e6 / FS)))

# ---------------------------------------------------------------- 模拟 AGD200 输入
say("")
say("=" * 72)
say("三、这些尖峰能活着进 AGD200 吗（模拟输入带宽 1 kHz）")
say("=" * 72)


def causal_lp(x, fc, order, fs):
    b, a = signal.butter(order, fc, btype="low", fs=fs)
    zi = signal.lfilter_zi(b, a) * x[0]
    y, _ = signal.lfilter(b, a, x, zi=zi)
    return y


for order in (1, 2):
    y = causal_lp(x, 1000.0, order, FS)
    y = y - np.median(y)
    dev2 = y - signal.medfilt(y, 201)
    peak = np.abs(dev2).max() * 1e3
    say("  %d 阶 1 kHz 低通后：std %.4f mV  Vpp %.2f mV  单点最大偏离 %.3f mV"
        % (order, y.std() * 1e3, np.ptp(y) * 1e3, peak))
    say("      → 占 AGD200 台阶（%.2f mV）的 %.2f 个，%s"
        % (LSB_AGD * 1e3, peak / (LSB_AGD * 1e3),
           "看不见" if peak < LSB_AGD * 1e3 / 2 else "能看见"))

# ---------------------------------------------------------------- 量化
say("")
say("=" * 72)
say("四、量化台阶折力（12 bit / ±12 V，台阶 5.86 mV）")
say("=" * 72)
say("  桥压   灵敏度      5 mN 对应差分 15.82 με")
for vb, mv in ((2.0, 5.0), (4.0, 10.0)):
    lsb_ue = LSB_AGD * 1e3 / mv
    say("  %3.0f V   %4.1f mV/με   台阶 %.3f με   5 mN → %.1f mV = %.1f 台阶   1 台阶 = 0.316*%.2f = %.3f mN"
        % (vb, mv, lsb_ue, 15.82 * mv, 15.82 * mv / (LSB_AGD * 1e3), lsb_ue, lsb_ue * 0.316))

# ---------------------------------------------------------------- 延迟预算
say("")
say("=" * 72)
say("五、延迟预算（相位滞后换算到 %.0f Hz）" % F_LOOP)
say("=" * 72)
say("  延迟 t ms → 相位 = t/1000 × 360 × %.0f = %.0f° × t" % (F_LOOP, F_LOOP * 0.36))
say("")


def gdelay(b, a, fs):
    """dc 处的群延迟（秒），用数值微分。"""
    w, h = signal.freqz(b, a, worN=np.logspace(-5, -1, 4000) * np.pi * 2, fs=fs)
    ph = np.unwrap(np.angle(h))
    return -np.gradient(ph, w)[-1]


def phase_at(b, a, f, fs):
    """在 f Hz 处的相位滞后（度，正数）。"""
    w, h = signal.freqz(b, a, worN=[f], fs=fs)
    return -np.angle(h[0]) * 180 / np.pi


rows = []


def add(name, ph, note=""):
    rows.append((name, ph, ph / (360 * F_LOOP) * 1000, note))


for fs in (1000.0, 2000.0):
    add("%.0f Hz 采样零阶保持 T/2" % fs, 180 * F_LOOP / fs, "改不了")
for fc in (100.0, 200.0, 300.0):
    add("1 阶低通 %g Hz" % fc, phase_at(*signal.butter(1, fc, btype="low", fs=1000.0), F_LOOP, 1000.0))
for fc in (200.0, 300.0, 400.0):
    add("2 阶巴特沃斯 %g Hz" % fc, phase_at(*signal.butter(2, fc, btype="low", fs=1000.0), F_LOOP, 1000.0))
add("3 点中值 @1 kHz", 180 * F_LOOP / 1000.0 * 1.0)
add("5 点中值 @1 kHz", 180 * F_LOOP / 1000.0 * 2.0)
add("2 阶 1 kHz 模拟输入（硬件，已有）", phase_at(*signal.butter(2, 1000, fs=1e5), F_LOOP, 1e5))
add("XL2102A 10 Hz 低通（现有设置）", phase_at(*signal.butter(1, 10, fs=1e5), F_LOOP, 1e5), "必须换掉")

say("  %-36s %8s %8s  %s" % ("环节", "相位°", "等效ms", "备注"))
for name, ph, ms, note in rows:
    say("  %-36s %8.1f %8.2f  %s" % (name, ph, ms, note))

say("")
say("  预算：反馈链路（采样保持+模拟前端+数字滤波）在 %.0f Hz 处的相位合计"
    " ≤ 100°（对应 50° 裕度），" % F_LOOP)
say("        其中零阶保持 27° + AGD200 模拟前端 12° 已经占掉 39°，留给数字滤波约 60°"
    " = 1.1 ms。")

# ---------------------------------------------------------------- 图
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
matplotlib.rcParams["axes.unicode_minus"] = False

fig, ax = plt.subplots(2, 2, figsize=(13, 8))
fig.suptitle("滤波设计依据 · 实测 1 s 波形（XL2102A 50 档 2 V 10 Hz 低通）", fontsize=13)

ts = (t - t[0]) * 1e3
ax[0, 0].plot(ts, x * 1e3, lw=0.4, color="#3b7", label="原始")
ax[0, 0].plot(ts, signal.medfilt(x, 201) * 1e3, lw=1.0, color="#333", label="2 ms 中值（当真值）")
ax[0, 0].set_xlim(0, 1000)
ax[0, 0].set_xlabel("时间 ms")
ax[0, 0].set_ylabel("mV")
ax[0, 0].set_title("1 s 全貌：孤立尖峰")
ax[0, 0].legend(fontsize=8, loc="upper right")

ax[0, 1].hist(x * 1e3, bins=200, color="#888")
ax[0, 1].axvline(LSB_AGD * 1e3 / 2, color="r", ls="--", lw=1, label="半个 AGD200 台阶 2.9 mV")
ax[0, 1].axvline(-LSB_AGD * 1e3 / 2, color="r", ls="--", lw=1)
ax[0, 1].set_yscale("log")
ax[0, 1].set_xlabel("mV")
ax[0, 1].set_title("幅值分布：99.98% 落在半个台阶内")
ax[0, 1].legend(fontsize=8)

f, pxx = signal.welch(x, FS, nperseg=8192)
ax[1, 0].semilogx(f, 10 * np.log10(pxx), lw=0.8, color="#36c")
ax[1, 0].axvline(10, color="#e90", ls="--", lw=1, label="XL2102A 低通档 10 Hz")
ax[1, 0].axvline(1000, color="r", ls="--", lw=1, label="AGD200 输入带宽 1 kHz")
ax[1, 0].annotate("10 Hz 档确实生效\n（>10 Hz 按 20 dB/dec 滚降）", xy=(20, -96),
                  fontsize=8, color="#e90")
ax[1, 0].annotate("1 kHz 以上这段是\n滤波器之后串进来的", xy=(2000, -112),
                  fontsize=8, color="r")
ax[1, 0].set_xlim(1, 5e4)
ax[1, 0].set_ylim(-120, -84)
ax[1, 0].set_xlabel("Hz")
ax[1, 0].set_ylabel("dB/Hz")
ax[1, 0].set_title("噪声谱：10 Hz 档在起作用，环路必须换档")
ax[1, 0].legend(fontsize=8, loc="upper right")

for fc, lab in ((300, "2 阶 300 Hz"), (200, "2 阶 200 Hz")):
    b, a = signal.butter(2, fc, btype="low", fs=1000.0)
    w, h = signal.freqz(b, a, worN=np.linspace(0.01, 499, 2000), fs=1000.0)
    ax[1, 1].plot(w, np.unwrap(np.angle(h)) * 180 / np.pi, lw=1.2, label=lab)
ax[1, 1].axvline(F_LOOP, color="k", ls=":", lw=1)
ax[1, 1].text(F_LOOP + 6, -20, "力环 %.0f Hz" % F_LOOP, fontsize=8)
ax[1, 1].axhline(-180, color="r", ls="--", lw=1)
ax[1, 1].set_ylim(-200, 0)
ax[1, 1].set_xlabel("Hz")
ax[1, 1].set_ylabel("相位 °")
ax[1, 1].set_title("低通 cutoff 越靠近环路带宽，相位越吃紧")
ax[1, 1].legend(fontsize=8, loc="lower left")

fig.tight_layout()
fig.savefig(os.path.join(HERE, "滤波设计图.png"), dpi=130)

with io.open(os.path.join(HERE, "out_核算.txt"), "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
print("\n写出 out_核算.txt / 滤波设计图.png")
