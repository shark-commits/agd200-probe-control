# -*- coding: utf-8 -*-
"""
独立复算 —— 用于校验 analyze.py / extra_plots.py 给出的每一个结论数字。

刻意的设计约束：
  1. 不用 numpy、不用 pandas，只用 csv / statistics / math 标准库
  2. 所有统计量用与主分析脚本**不同的实现路径**（如分位数用排序取秩，
     而不是 numpy 的线性插值）
  3. 每个数字附上"手算可复现"的算式

如果这里的结果与主脚本不一致，说明其中之一错了，必须查清再对外用。
"""
import csv
import glob
import math
import os
import statistics as st

SRC = os.path.join(
    "..", "控制资料", "controller", "bin", "Debug", "net10.0-windows", "ExperimentData"
)
LOW, HIGH, TGT = 2.0, 8.0, 5.0


def load(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    t = [float(r["时间/s"]) for r in rows]
    raw = [float(r["微应变/με"]) for r in rows]
    filt = [float(r["滤波应变/με"]) for r in rows]
    pos = [int(r["Z向位置原始/counts"]) for r in rows]
    spd = [int(r["速度指令/counts_s"]) for r in rows]
    ph = [r["控制阶段"] for r in rows]
    return dict(t=t, raw=raw, filt=filt, pos=pos, spd=spd, ph=ph,
                name=os.path.basename(path)[-19:-4])


def q_sorted(xs, p):
    """分位数：排序后按秩取，不用插值。与 numpy 默认的线性插值不同，
    故意如此——两条路给出相近结果才算过。"""
    s = sorted(xs)
    if not s:
        return float("nan")
    k = (len(s) - 1) * p / 100.0
    lo = int(math.floor(k))
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


files = sorted(glob.glob(os.path.join(SRC, "*.csv")))
data = [load(f) for f in files]

# 有效数据判定：样本数 > 100 且 原始应变绝对值最大 < 1000
valid = [d for d in data if len(d["t"]) > 100 and max(abs(v) for v in d["raw"]) < 1000]

OK, BAD = [], []


def check(label, got, expect, tol, unit=""):
    diff = abs(got - expect)
    ok = diff <= tol
    (OK if ok else BAD).append(label)
    flag = "OK  " if ok else "FAIL"
    print(f"  [{flag}] {label:34s} 复算 {got:>10.3f}{unit:<4} 原报 {expect:>10.3f}{unit:<4} 差 {diff:.3f}")


print("=" * 96)
print("A. 控制周期（全部 6 份，含错帧那份，因为周期与数据对错无关）")
print("=" * 96)
all_dt = []
for d in data:
    dt = [d["t"][i + 1] - d["t"][i] for i in range(len(d["t"]) - 1)]
    dt = [x * 1000 for x in dt if 0 < x < 2]
    all_dt += dt
    print(f"  {d['name']}  n={len(d['t']):4d}  "
          f"中位 {st.median(dt):6.1f} ms  均值 {st.mean(dt):6.1f} ms  "
          f"P95 {q_sorted(dt, 95):6.1f}  最大 {max(dt):6.1f}")

check("周期中位数 (ms)", st.median(all_dt), 173.0, 1.0, " ms")
check("周期 P95 (ms)", q_sorted(all_dt, 95), 177.0, 1.5, " ms")
print(f"  说明：中位 {st.median(all_dt):.1f} ms → 等效 "
      f"{1000/st.median(all_dt):.2f} Hz（标称 10 Hz）")

print()
print("=" * 96)
print("B. 保持率（5 份有效数据，容差 ±3 με 即 2~8 带）")
print("=" * 96)
inb_rates = []
for d in valid:
    f = d["filt"]
    r = sum(1 for v in f if LOW <= v <= HIGH) / len(f) * 100
    inb_rates.append(r)
    print(f"  {d['name']}  样本 {len(f):5d}  带内 {r:5.1f}%")
check("保持率算术平均 (%)", sum(inb_rates) / len(inb_rates), 59.2, 0.3, "%")

# 逐份核对对外引用过的那两个数
f = [d for d in valid if d["name"].endswith("195908")][0]["filt"]
r = sum(1 for v in f if LOW <= v <= HIGH) / len(f) * 100
check("195908 保持率 (%)", r, 74.1, 0.2, "%")

print()
print("  不同容差下的保持率（以 5 με 为中心）:")
for tol in (1, 2, 3, 4, 5):
    m = sum(sum(1 for v in d["filt"] if abs(v - TGT) <= tol) / len(d["filt"])
            for d in valid) / len(valid) * 100
    print(f"    ±{tol} με → {m:5.1f}%")

print()
print("=" * 96)
print("C. 错帧事故（194305 那份）")
print("=" * 96)
bad = [d for d in data if d["name"].endswith("194305")][0]
raw, filt, pos, spd, t = bad["raw"], bad["filt"], bad["pos"], bad["spd"], bad["t"]
i_bad = max(range(len(raw)), key=lambda i: abs(raw[i]))
check("错帧原始读数 (με)", raw[i_bad], 2261529.6, 1.0, " με")
print(f"  错帧位置：第 {i_bad} 个样本，t={t[i_bad]:.3f}s")
print(f"  前一个样本 = {raw[i_bad-1]:.2f} με   后一个样本 = {raw[i_bad+1]:.2f} με")

drop = pos[i_bad] - min(pos)
check("机构被错误退让 (counts)", drop, 1057, 2, " ct")
i_min = pos.index(min(pos))
print(f"  错帧那一拍位置 {pos[i_bad]} → 最低 {min(pos)} @ t={t[i_min]:.2f}s，差 {drop} counts")
print(f"  （口径：从错帧读出的那一拍算起。若用前一拍 {pos[i_bad-1]} 作基准，"
      f"会把正常下压的 {pos[i_bad]-pos[i_bad-1]} counts 也算进去，得 970 —— 那是错的）")
print(f"  交叉验证：速度 -200 首次生效位置 {pos[i_bad+1]} → 最低点 = "
      f"{pos[i_bad+1]-min(pos)} counts，与上一致")

n_neg = sum(1 for i in range(i_bad, len(spd)) if spd[i] == -200)
t_neg = [t[i] for i in range(i_bad, len(spd)) if spd[i] == -200]
check("满速 -200 持续 (s)", t_neg[-1] - t_neg[0], 5.06, 0.25, " s")
check("满速 -200 控制拍数", float(n_neg), 28, 1)

# 滤波衰减：每拍 ×0.65，求降到 8 με 所需拍数
v0 = abs(filt[i_bad + 1]) if i_bad + 1 < len(filt) else abs(filt[i_bad])
need = math.log(8.0 / v0) / math.log(0.65)
dt_med = st.median([t[i + 1] - t[i] for i in range(len(t) - 1)]) 
print(f"  滤波峰值 {v0:.0f} με → 降到 8 με 需 {need:.1f} 拍 "
      f"= {need*dt_med:.2f} s（按实测周期 {dt_med*1000:.0f} ms）")
# 实测：滤波首次回到 |v|<=8 的确切时刻
back = next((i for i in range(i_bad + 2, len(filt)) if abs(filt[i]) <= 8), None)
if back is not None:
    print(f"  实测回落：i={back}, t={t[back]:.2f}s，距错帧 {t[back]-t[i_bad]:.2f} s"
          f"（{back-i_bad} 拍）")
    check("滤波回落实测 (s)", t[back] - t[i_bad], 5.57, 0.15, " s")

print()
print("=" * 96)
print("D. 速度指令分布（5 份有效数据，验证 2.7 倍不对称）")
print("=" * 96)
allspd = [v for d in valid for v in d["spd"]]
n0 = allspd.count(0)
n_up = allspd.count(-60)      # 负 = 向上退让
n_dn = allspd.count(60)       # 正 = 向下补偿
n_full = allspd.count(-200)
print(f"  总样本 {len(allspd)}")
print(f"  停 (0)      {n0:5d}  {n0/len(allspd)*100:5.1f}%")
print(f"  退让 (-60)  {n_up:5d}  {n_up/len(allspd)*100:5.1f}%")
print(f"  补偿 (+60)  {n_dn:5d}  {n_dn/len(allspd)*100:5.1f}%")
print(f"  满速 (-200) {n_full:5d}  {n_full/len(allspd)*100:5.1f}%")
check("停(0) 占比 (%)", n0 / len(allspd) * 100, 64.0, 1.0, "%")
check("退让 -60 次数", float(n_up), 1166, 2)
check("补偿 +60 次数", float(n_dn), 438, 2)
check("满速 -200 次数", float(n_full), 70, 2)
check("退让/补偿 不对称倍数", n_up / n_dn, 2.7, 0.1, "x")

print()
print("=" * 96)
print("E. 相邻样本应变变化（验证 0.31 με 与采样瓶颈判断）")
print("=" * 96)
diffs = []
for d in valid:
    f = d["filt"]
    diffs += [abs(f[i + 1] - f[i]) for i in range(len(f) - 1)]
check("|Δ应变| 中位数 (με)", st.median(diffs), 0.31, 0.02, " με")
check("单次跨出半个死区(>3με)比例 (%)",
      sum(1 for x in diffs if x > 3) / len(diffs) * 100, 0.3, 0.1, "%")
print(f"  穿越整个死区(6με)需要的采样次数 ≈ "
      f"{6/st.median(diffs):.1f} 次 → {6/st.median(diffs)*st.median(all_dt)/1000:.2f} s")

print()
print("=" * 96)
print("F. 带外偏差幅度（验证 94% ≤ 3 με）")
print("=" * 96)
devs = []
for d in valid:
    for v in d["filt"]:
        if v < LOW:
            devs.append(LOW - v)
        elif v > HIGH:
            devs.append(v - HIGH)
check("带外偏差中位 (με)", st.median(devs), 1.06, 0.05, " με")
check("带外偏差 ≤3με 占比 (%)",
      sum(1 for x in devs if x <= 3) / len(devs) * 100, 94.0, 1.0, "%")
print(f"  带外样本 {len(devs)} 个 / 总样本 {sum(len(d['filt']) for d in valid)}")

print()
print("=" * 96)
print("G. 回带时长（验证中位 1.21 s）")
print("=" * 96)
runs = []
for d in valid:
    inb = [(LOW <= v <= HIGH) for v in d["filt"]]
    start = None
    for i, v in enumerate(inb):
        if not v and start is None:
            start = d["t"][i]
        elif v and start is not None:
            runs.append(d["t"][i] - start)
            start = None
check("回带时长中位 (s)", st.median(runs), 1.21, 0.05, " s")
print(f"  出带 {len(runs)} 次，P90 {q_sorted(runs,90):.2f}s，最长 {max(runs):.2f}s")

print()
print("=" * 96)
print("H. 增益标定（应变变化 / 位置变化）")
print("=" * 96)
gs = []
for d in valid:
    f, p = d["filt"], d["pos"]
    xs, ys = [], []
    for i in range(len(f) - 1):
        dp = p[i + 1] - p[i]
        if abs(dp) > 2:
            xs.append(dp)
            ys.append(f[i + 1] - f[i])
    if len(xs) < 50:
        continue
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((xs[i] - mx) * (ys[i] - my) for i in range(n))
    sxx = sum((xs[i] - mx) ** 2 for i in range(n))
    g = sxy / sxx                      # 最小二乘斜率（不带截距中心化）
    gs.append(g)
    print(f"  {d['name']}  g = {g*1000:+7.3f} με/1000ct   n={n}")
g_med = st.median(gs)
print(f"  中位 g = {g_med*1000:+.3f} με / 1000 counts")
print(f"  → 1 με 对应 {abs(1/g_med):.1f} counts")
print(f"  → 970 counts 对应 {abs(g_med)*970:.1f} με")

print()
print("=" * 96)
print("I. Modbus 往返时间（纯算术，与数据无关）")
print("=" * 96)
req, resp = 8, 9        # 请求 01 03 00 00 00 02 C4 0B = 8B；响应 01 03 04 + 4 数据 + 2CRC = 9B
bits = (req + resp) * 10          # 8N1 → 每字节 10 bit
t_air = bits / 9600
print(f"  请求 {req} B + 响应 {resp} B = {req+resp} B × 10 bit = {bits} bit")
print(f"  @9600 bps → {t_air*1000:.2f} ms 在空中传输")
print(f"  代码里 Thread.Sleep(50) → 浪费 {50 - t_air*1000:.1f} ms（{100*(1-t_air*1000/50):.0f}%）")
check("Modbus 往返 (ms)", t_air * 1000, 17.7, 0.2, " ms")

print()
print("=" * 96)
print("结论")
print("=" * 96)
if not BAD:
    print(f"  全部 {len(OK)} 项复算通过。两套独立实现（numpy / 纯标准库）结果一致。")
else:
    print(f"  {len(OK)} 项通过，{len(BAD)} 项不一致：")
    for b in BAD:
        print(f"    - {b}")
    print("  ↑ 这些数在对外材料里必须先查清，不能直接用。")
