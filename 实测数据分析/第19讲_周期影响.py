# -*- coding: utf-8 -*-
"""
第 19 讲：控制周期 T 对保持率的影响

方法：
  真实数据是按 173 ms 采样的。要把 T 降到 20 ms，只能把「轮廓扰动 w」
  在时间轴上插值加密（假设轮廓连续、w 与控制无关）。
  插值用线性，不引入新的高频成分。

局限（必须写进报告）：
  - 真实系统降周期后，w 的细节可能与插值结果不同（我们只有 173 ms 的观测）
  - 所以结论只用于判断趋势，不能当精确预测

三种滤波处理方式（这一条最容易搞混）：
  A. α 保持不变        → τ 随 T 变小，滤波本身变快（但物理上没理由）
  B. τ 保持不变        → α 必须随 T 调小，滤波延迟不变（最保守）
  C. 固定用 α = 0.70   → 同样随 T 变小
"""
import importlib.util
import glob
import os
import numpy as np

spec = importlib.util.spec_from_file_location("m", "第18讲_闭环仿真.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

T0 = 0.173
files = sorted(glob.glob(os.path.join(os.path.dirname(m.SRC), "*.csv")))
raw = []
for f in files:
    d = m.loads(f)
    if d is not None:
        F, V = d
        raw.append((F, V, m.infer_w(F, V)))


def resample(w, T_new):
    """把 w 从 T0 网格线性插值到 T_new 网格（总时长不变）"""
    n_new = int(round(len(w) * T0 / T_new))
    t_old = np.arange(len(w)) * T0
    t_new = np.arange(n_new) * T_new
    return np.interp(t_new, t_old, w)


def run(T_new, ctrl, alpha, w_list):
    """在 T_new 下跑闭环"""
    tk = tn = 0
    runs = []
    for F, V, w in w_list:
        w2 = resample(w, T_new)
        n = len(w2)
        Fraw = np.empty(n)
        Ff = np.empty(n)
        v = np.empty(n)
        Fraw[0] = F[0]
        Ff[0] = F[0]
        for k in range(n):
            v[k] = ctrl(Ff[k])
            if k + 1 < n:
                Fraw[k + 1] = Fraw[k] + T_new * (m.G * v[k] + w2[k])
                Ff[k + 1] = alpha * Fraw[k + 1] + (1 - alpha) * Ff[k]
        inb = (Ff >= m.LO) & (Ff <= m.HI)
        tk += inb.sum()
        tn += n
        start = None
        for k in range(n):
            if not inb[k] and start is None:
                start = k
            elif inb[k] and start is not None:
                runs.append((k - start) * T_new)
                start = None
    return tk / tn * 100, (np.median(runs) if runs else 0)


if __name__ == "__main__":
    tau0 = -T0 / np.log(1 - 0.35)   # 现状滤波的时间常数 402 ms

    print("=" * 78)
    print("实验一：只降周期，控制律和滤波都不动（老算法，α 固定 0.35）")
    print("=" * 78)
    print(f"{'周期 T':>10}{'保持率':>10}{'滤波 τ':>10}{'回带中位':>10}")
    print("-" * 78)
    for T in (0.173, 0.100, 0.050, 0.020, 0.010):
        k, med = run(T, m.ctrl_old, 0.35, raw)
        tau = -T / np.log(1 - 0.35)
        print(f"{T*1000:>8.0f}ms{k:>9.1f}%{tau*1000:>9.0f}ms{med:>9.2f}s")

    print()
    print("=" * 78)
    print("实验二：周期 + 控制律一起改（按中心 ±2，α=0.70）")
    print("=" * 78)
    print(f"{'周期 T':>10}{'保持率':>10}{'滤波 τ':>10}{'回带中位':>10}")
    print("-" * 78)
    ctrl2 = m.make_center(2.0)
    for T in (0.173, 0.100, 0.050, 0.020, 0.010):
        k, med = run(T, ctrl2, 0.70, raw)
        tau = -T / np.log(1 - 0.70)
        print(f"{T*1000:>8.0f}ms{k:>9.1f}%{tau*1000:>9.0f}ms{med:>9.2f}s")

    print()
    print("=" * 78)
    print("实验三：保持滤波物理特性不变（τ 固定 402 ms，α 随 T 调小）")
    print("=" * 78)
    print(f"{'周期 T':>10}{'需要 α':>10}{'保持率(老算法)':>16}{'保持率(按中心±2)':>18}")
    print("-" * 78)
    for T in (0.173, 0.100, 0.050, 0.020):
        a = 1 - np.exp(-T / tau0)
        k1, _ = run(T, m.ctrl_old, a, raw)
        k2, _ = run(T, ctrl2, a, raw)
        print(f"{T*1000:>8.0f}ms{a:>10.3f}{k1:>15.1f}%{k2:>17.1f}%")
