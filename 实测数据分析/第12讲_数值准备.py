# -*- coding: utf-8 -*-
"""第 12 讲：延迟 -> 可用带宽上限 -> 带宽窗口。"""
import math

DEG = 180.0 / math.pi
PM_REQ = 50.0          # 要求的相位裕度 deg


def bw_limit(tau_d, pm=PM_REQ):
    """纯延迟 tau_d 下，相位裕度还剩 pm 时的开环穿越频率上限 (Hz)。"""
    w = math.radians(180.0 - pm) / tau_d      # rad/s
    return w, w / (2 * math.pi)


def tau_for_bw(f_bw, pm=PM_REQ):
    """要达到 f_bw 的带宽，允许的最大延迟。"""
    w = 2 * math.pi * f_bw
    return math.radians(180.0 - pm) / w


print("=" * 76)
print("一、当前系统的延迟构成与带宽上限")
print("=" * 76)
T = 0.173
tau_filt = 0.2867          # alpha=0.35 在 0.5Hz 的等效延迟
parts = [
    ("采样滞后 T/2", T / 2),
    ("滤波等效延迟", tau_filt),
    ("Modbus 往返", 0.0177),
    ("电机减速停响应", 0.010),
]
tot = sum(v for _, v in parts)
for name, v in parts:
    print(f"  {name:20s} {v*1000:7.1f} ms")
print(f"  {'合计':20s} {tot*1000:7.1f} ms")
w, f = bw_limit(tot)
print(f"\n  相位裕度 {PM_REQ:.0f}° 时，开环穿越频率上限 = {w:.2f} rad/s = {f:.2f} Hz")

print()
print("=" * 76)
print("二、扰动要压住，需要多少带宽")
print("=" * 76)
f_dist = 0.5               # 轮廓特征频率 Hz
for mult in (1, 2, 3, 5):
    need = f_dist * mult
    tau_ok = tau_for_bw(need)
    print(f"  带宽 = {mult}×{f_dist} = {need:.1f} Hz  -> 允许延迟 <= {tau_ok*1000:6.1f} ms"
          f"   {'✔ 现状满足' if tot <= tau_ok else '✘ 现状不满足，差 %.1f 倍' % (tot/tau_ok)}")

print()
print("=" * 76)
print("三、去掉慢滤波之后会怎样")
print("=" * 76)
tot2 = T / 2 + 0.0177 + 0.010
w2, f2 = bw_limit(tot2)
print(f"  延迟 {tot2*1000:.1f} ms  ->  带宽上限 {f2:.2f} Hz")
for mult in (1, 2, 3, 5):
    need = f_dist * mult
    tau_ok = tau_for_bw(need)
    print(f"  带宽 {need:.1f} Hz 需要延迟 <= {tau_ok*1000:6.1f} ms  "
          f"{'✔' if tot2 <= tau_ok else '✘'}")

print()
print("=" * 76)
print("四、力信号走模拟量（延迟趋零）")
print("=" * 76)
for tau_d in (1e-3, 1e-4):
    w3, f3 = bw_limit(tau_d)
    print(f"  延迟 {tau_d*1000:.2f} ms -> 带宽上限 {f3:.0f} Hz")
print(f"  机械谐振 61 Hz -> 带宽上限仍受谐振约束，实际取 10~20 Hz 较稳妥")

print()
print("=" * 76)
print("五、增益限制：为什么不能靠加大增益解决")
print("=" * 76)
print("  延迟造成的相位滞后 = 57.3 × f(Hz) × τ_d(s) 度")
for f in (0.5, 1, 2, 5, 10, 61):
    lag = DEG * 2 * math.pi * f * tot
    print(f"    f = {f:5.1f} Hz -> 相位滞后 {lag:8.1f}°  "
          f"{'（已超 180°，必振）' if lag > 180 else ''}")
