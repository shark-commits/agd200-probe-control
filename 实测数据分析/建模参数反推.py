# -*- coding: utf-8 -*-
"""从真实数据反推三个建模参数：轮廓变化速率、实际速度跟随、零点漂移。"""
import csv
import glob
import os
import numpy as np

SRC = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData"
LOW, HIGH = 2.0, 8.0

rows_all = []
for f in sorted(glob.glob(os.path.join(SRC, "*.csv"))):
    r = list(csv.DictReader(open(f, encoding="utf-8-sig")))
    t = np.array([float(x["时间/s"]) for x in r])
    raw = np.array([float(x["微应变/με"]) for x in r])
    filt = np.array([float(x["滤波应变/με"]) for x in r])
    pos = np.array([int(x["Z向位置原始/counts"]) for x in r], float)
    spd = np.array([int(x["速度指令/counts_s"]) for x in r])
    ph = [x["控制阶段"] for x in r]
    if len(t) < 200 or np.abs(raw).max() > 1000:
        continue
    rows_all.append((os.path.basename(f)[-10:-4], t, filt, pos, spd, ph))

print("=" * 78)
print("一、轮廓变化速率：找「电机不动」的连续段，看力自己怎么漂")
print("=" * 78)
print("  原理：电机停着（速度=0）时位置不变，力还在变，")
print("        那只能是工件在动。这一段的 dF/dt 就是轮廓变化率。")
print()

G = 17.559 / 1000.0   # με per count  = 0.017559  (即 1 με = 57 counts)
rates = []
for name, t, filt, pos, spd, ph in rows_all:
    runs, start = [], None
    for i in range(len(spd)):
        if spd[i] == 0 and ph[i] == "Tracking":
            if start is None:
                start = i
        else:
            if start is not None and i - start >= 4:
                runs.append((start, i))
            start = None
    for a, b in runs:
        if t[b - 1] - t[a] < 0.5:
            continue
        df = filt[b - 1] - filt[a]
        dt = t[b - 1] - t[a]
        rates.append(df / dt)

rates = np.array(rates)
print(f"  找到 {len(rates)} 个「停住」段（≥0.5 秒）")
print(f"  力漂移速率：中位 {np.median(rates):+.3f} με/s  "
      f"P10 {np.percentile(rates,10):+.3f}  P90 {np.percentile(rates,90):+.3f}")
print(f"  |速率| 中位 {np.median(np.abs(rates)):.3f} με/s")
print()
med = np.median(np.abs(rates))
print(f"  → 折算成位置速率（除以 0.017559 με/count）：{med/G:+.0f} counts/s")
print(f"  → 这是「为了跟上轮廓，探针需要移动的速度」")
print()

print("=" * 78)
print("二、实际速度跟随：指令给了速度，位置真的按这个速度走吗")
print("=" * 78)
ratios = []
for name, t, filt, pos, spd, ph in rows_all:
    for i in range(len(spd) - 1):
        if spd[i] != 0 and spd[i] == spd[i + 1] and ph[i] == "Tracking":
            dt = t[i + 1] - t[i]
            if not (0.1 < dt < 0.3):
                continue
            v_act = (pos[i + 1] - pos[i]) / dt
            ratios.append(v_act / spd[i])

ratios = np.array(ratios)
keep = ratios[(ratios > 0.2) & (ratios < 3)]
print(f"  有效样本 {len(keep)} 个（同速度连续两拍）")
print(f"  实际/指令 比值：中位 {np.median(keep):.2f}  "
      f"P25 {np.percentile(keep,25):.2f}  P75 {np.percentile(keep,75):.2f}")
print()
print(f"  ★ 中位 {np.median(keep):.2f} 意味着：指令 100 counts/s，实际只有 "
      f"{np.median(keep)*100:.0f} counts/s")
print(f"    原因：Stop() 是平滑减速，Jog 换向要加减速过程。")
print()

print("=" * 78)
print("三、建模要用的参数汇总")
print("=" * 78)
print(f"  增益 g            = {G*1000:.3f} με / 1000 counts  （即 1 με = {1/G*1e-3:.0f} counts）")
print(f"  轮廓速率 v_c      ≈ {med:.2f} με/s  = {med/G:.0f} counts/s")
print(f"  速度跟随系数       ≈ {np.median(keep):.2f}")
print(f"  控制周期 T        = 0.173 s")
print(f"  滤波 alpha        = 0.35")
print(f"  死区              = 2 ~ 8 με")
print(f"  增益下/上          = 90 / 45 counts/(s·με)")
print(f"  限幅下/上          = 350 / 200 counts/s")
print(f"  最小速度           = 60 counts/s")
