# -*- coding: utf-8 -*-
"""分清「真停住」和「工件在动」两类情况，得到真实的轮廓速率。"""
import csv
import glob
import os
import numpy as np

SRC = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData"
G = 17.559 / 1000.0      # με per count

data = []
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
    data.append((os.path.basename(f)[-10:-4], t, filt, pos, spd, ph))

segs = []
for name, t, filt, pos, spd, ph in data:
    start = None
    for i in range(len(spd)):
        ok = spd[i] == 0 and ph[i] == "Tracking"
        if ok and start is None:
            start = i
        elif not ok and start is not None:
            if i - start >= 4 and t[i - 1] - t[start] >= 0.5:
                segs.append((name, t[start], t[i - 1],
                             filt[start], filt[i - 1],
                             pos[start], pos[i - 1]))
            start = None

print("=" * 78)
print("366 个「电机停住」段，分成三类")
print("=" * 78)
r_all, r_move = [], []
static = 0
for name, t0, t1, f0, f1, p0, p1 in segs:
    df, dt = f1 - f0, t1 - t0
    rate = df / dt
    pos_moved = abs(p1 - p0)
    r_all.append(rate)
    if abs(rate) > 0.5:                      # 力明显在变
        r_move.append(rate)
    if abs(rate) <= 0.5 and pos_moved <= 3:
        static += 1

r_all, r_move = np.array(r_all), np.array(r_move)

print(f"  全部 {len(r_all)} 段：|速率| 中位 {np.median(np.abs(r_all)):.3f} με/s")
print(f"  其中 {static} 段是「力几乎不动 + 位置也不动」→ 工件真的停着，人在歇手")
print(f"  另 {len(r_move)} 段力明显在变（|速率|>0.5 με/s）→ 工件正在移动")
print()
if len(r_move):
    print(f"  ★ 工件移动时的轮廓速率（取绝对值）：")
    print(f"      中位 {np.median(np.abs(r_move)):.2f} με/s")
    print(f"      P25  {np.percentile(np.abs(r_move), 25):.2f}  "
          f"P75 {np.percentile(np.abs(r_move), 75):.2f}  "
          f"最大 {np.max(np.abs(r_move)):.2f}")
    print(f"    方向：正 {np.sum(r_move>0)} 段　负 {np.sum(r_move<0)} 段")
    print()
    v = np.median(np.abs(r_move))
    print(f"  → 折算：{v/G:.0f} counts/s")
    print(f"  → 最小补偿速度 60 counts/s 是它的 {60/(v/G):.1f} 倍")

print()
print("=" * 78)
print("这个结果说明了什么")
print("=" * 78)
v = np.median(np.abs(r_move)) / G if len(r_move) else 0
print(f"  工件移动时，为了跟上轮廓，探针只需要动 {v:.0f} counts/s 左右。")
print(f"  但代码的最小补偿速度是 60 counts/s。")
print(f"  → 一动就是 {60/max(v,1):.1f} 倍过量。")
print()
print(f"  换算成力：60 counts/s × {G:.5f} με/count = {60*G:.2f} με/s")
print(f"  也就是说，只要开始补偿，力每秒变化 {60*G:.2f} με。")
print(f"  死区宽度是 6 με，穿过去只要 {6/(60*G):.2f} 秒。")
print()
print(f"  而控制周期 0.173 秒。所以每一拍里，力已经变化 "
      f"{0.173*60*G:.2f} με 了（死区宽度的 {0.173*60*G/6*100:.0f}%）。")
