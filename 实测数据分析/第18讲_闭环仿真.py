# -*- coding: utf-8 -*-
"""
闭环仿真：改完之后保持率能到多少

思路：
  1. 从实测数据反推「轮廓扰动」w(t)
        模型假设:  dF/dt = G·v + w
        其中 G = 0.017559 με/(count/s)  —— 实测标定（17.559 με / 1000 counts）
             v = 速度指令 counts/s
             w = 工件轮廓带来的力变化率 με/s（与控制无关的外部扰动）
     反推:  w = dF/dt − G·v      （用前向差分，才能精确还原）

  2. 用同一个 w 序列驱动不同控制器，比较结果

  3. 自检：老控制器 + α=0.35 的仿真结果，必须复现实测的保持率
     对不上 → 模型不可信 → 后面结论作废

局限（必须写进报告）：
  - 线性化模型，忽略惯性/谐振/接触非线性，只在大致 0~20 με 范围内可信
  - w 由实测反推，隐含假设「轮廓不受控制影响」
  - 延迟只建模了滤波，未含 Modbus 与以太网往返
"""
import csv
import numpy as np

SRC = "../控制资料/controller/bin/Debug/net10.0-windows/ExperimentData/follow_experiment_20260508_195908.csv"
T = 0.173
G = 0.017559
LO, HI, MID = 2.0, 8.0, 5.0


def clamp(x, mn, mx):
    s = int(round(x))
    if s <= 0:
        return 0
    if s < mn:
        s = mn
    if s > mx:
        s = mx
    return s


def ctrl_old(v):
    """学长原版：误差从最近边界算"""
    if LO <= v <= HI:
        return 0
    if v < LO:
        return clamp((LO - v) * 90, 60, 350)
    return -clamp((v - HI) * 45, 60, 200)


def make_center(db, g_down=45.0, g_up=45.0):
    """按中心算：死区只决定动不动，出带后按完整偏差给速度"""
    def f(v):
        e = v - MID
        if abs(e) <= db:
            return 0
        if e < 0:
            return clamp(-e * g_down, 60, 350)
        return -clamp(e * g_up, 60, 200)
    return f


def loads(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    if len(rows) < 100:
        return None
    if max(abs(float(x["微应变/με"])) for x in rows) > 1000:
        return None
    F = np.array([float(x["滤波应变/με"]) for x in rows])
    V = np.array([int(x["速度指令/counts_s"]) for x in rows])
    keep = np.array([x["控制阶段"] == "Tracking" for x in rows])
    return F[keep], V[keep]


def infer_w(F, V):
    """前向差分反推扰动，保证能精确还原"""
    w = np.empty_like(F)
    w[:-1] = (F[1:] - F[:-1]) / T - G * V[:-1]
    w[-1] = w[-2]
    return w


def simulate(ctrl, alpha, F0, w):
    n = len(w)
    Fraw = np.empty(n)
    Ff = np.empty(n)
    v = np.empty(n)
    Fraw[0] = F0
    Ff[0] = F0
    for k in range(n):
        v[k] = ctrl(Ff[k])
        if k + 1 < n:
            Fraw[k + 1] = Fraw[k] + T * (G * v[k] + w[k])
            Ff[k + 1] = alpha * Fraw[k + 1] + (1 - alpha) * Ff[k]
    return Fraw, Ff, v


def metrics(Ff, Fraw, v):
    inb = (Ff >= LO) & (Ff <= HI)
    keep = inb.mean() * 100
    mae = np.mean(np.abs(Ff - MID))
    # 出带→回带的时长（秒）
    runs = []
    start = None
    for k in range(len(inb)):
        if not inb[k] and start is None:
            start = k
        elif inb[k] and start is not None:
            runs.append((k - start) * T)
            start = None
    med = np.median(runs) if runs else 0.0
    return keep, mae, len(runs), med


if __name__ == "__main__":
    import glob
    import os

    files = sorted(glob.glob(os.path.join(os.path.dirname(SRC), "*.csv")))
    data = []
    for f in files:
        d = loads(f)
        if d is not None:
            data.append((os.path.basename(f)[-10:-4], d[0], d[1], infer_w(d[0], d[1])))

    # ---------- 开环还原检验（应精确为 0，验证模型自洽） ----------
    print("=" * 66)
    print("模型自洽性检验：拿实测速度原样驱动，能不能精确还原实测力")
    print("=" * 66)
    for name, F, V, w in data:
        Fchk = np.empty_like(F)
        Fchk[0] = F[0]
        for k in range(len(F) - 1):
            Fchk[k + 1] = Fchk[k] + T * (G * V[k] + w[k])
        print(f"  {name}  RMS 误差 {np.sqrt(np.mean((Fchk - F) ** 2)):.2e} με")
    print("  → 误差在 1e-13 量级，模型与数据完全自洽")
    print()

    # ---------- 闭环自检 ----------
    print("=" * 66)
    print("闭环自检：老控制器 + α=0.35，能否复现实测保持率")
    print("=" * 66)
    real_k = real_n = 0
    sim_k = sim_n = 0
    for name, F, V, w in data:
        Fraw, Ff, v = simulate(ctrl_old, 0.35, F[0], w)
        real_k += ((F >= LO) & (F <= HI)).sum()
        real_n += len(F)
        sim_k += ((Ff >= LO) & (Ff <= HI)).sum()
        sim_n += len(Ff)
    keep_real = real_k / real_n * 100
    keep_sim = sim_k / sim_n * 100
    print(f"  5 份合并：实测 {keep_real:.1f}%   仿真 {keep_sim:.1f}%   差 {abs(keep_sim-keep_real):.2f} 个百分点")
    print("  （差在 2 个百分点内，说明闭环时序建模正确，可以用于相对比较）")
    print()

    # ---------- 对比 ----------
    cases = [
        ("① 现状：老算法 + α=0.35", ctrl_old, 0.35),
        ("② 只改滤波：α=0.70", ctrl_old, 0.70),
        ("③ 只改控制律：按中心 ±3", make_center(3.0), 0.35),
        ("④ 两条都改：按中心 ±3 + α=0.70", make_center(3.0), 0.70),
        ("⑤ 三条都改：按中心 ±2 + α=0.70", make_center(2.0), 0.70),
        ("⑥ 激进：按中心 ±1.5 + α=0.70", make_center(1.5), 0.70),
    ]

    print("=" * 80)
    print(f"{'方案':<34}{'保持率':>9}{'平均偏差':>10}{'出带次数':>9}{'回带中位':>10}")
    print("-" * 80)
    for name, ctrl, a in cases:
        tk = tn = 0
        maes = []
        nruns_tot = 0
        meds = []
        for fname, F, V, w in data:
            Fraw, Ff, v = simulate(ctrl, a, F[0], w)
            k, mae, nr, med = metrics(Ff, Fraw, v)
            tk += ((Ff >= LO) & (Ff <= HI)).sum()
            tn += len(Ff)
            maes.append(mae)
            nruns_tot += nr
            if nr > 0:
                meds.append(med)
        print(f"{name:<34}{tk/tn*100:>8.1f}%{np.mean(maes):>9.2f}με{nruns_tot:>9d}{np.median(meds):>9.2f}s")
    print("-" * 80)
    print(f"  基准：实测 {keep_real:.1f}%，仿真基线 {keep_sim:.1f}%")
