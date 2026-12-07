# -*- coding: utf-8 -*-
"""量化第 9 讲要用的三个数：滤波等效延迟、最小速度的影响、限幅饱和点。"""
import math

ALPHA = 0.35      # 代码里的 STRAIN_FILTER_ALPHA
f0 = 0.5          # 轮廓特征频率 Hz（1mm 凸起 / 0.5 mm/s）
G = 17.559 / 1000.0   # 实测标定：με per count


def filt_delay(T):
    """一阶低通在 f0 处的等效纯延迟。"""
    tau = -T / math.log(1 - ALPHA)
    w = 2 * math.pi * f0
    ph = math.atan(w * tau)
    return tau, math.degrees(ph), ph / w


print("=" * 74)
print("一、滤波器的等效延迟（一阶低通 y = a*x + (1-a)*y_prev）")
print("=" * 74)
for T in (0.173, 0.050, 0.018):
    tau, deg, td = filt_delay(T)
    print(f"周期 {T*1000:5.0f} ms | tau = {tau*1000:7.1f} ms | "
          f"{f0} Hz 处相位滞后 {deg:5.1f}° | 等效纯延迟 {td*1000:6.1f} ms")

print()
print("=" * 74)
print("二、总延迟 = 采样滞后(T/2) + 滤波等效延迟")
print("=" * 74)
for T in (0.173, 0.050, 0.018):
    tau, deg, td = filt_delay(T)
    tot = T / 2 + td
    print(f"周期 {T*1000:5.0f} ms : 采样 {T/2*1000:6.1f} + 滤波 {td*1000:6.1f} "
          f"= {tot*1000:6.1f} ms  |  延迟/周期 = {tot/T:4.2f}")

print()
print("=" * 74)
print("三、alpha 要多大，滤波延迟才不超过半个周期")
print("=" * 74)
for T in (0.173, 0.018):
    w = 2 * math.pi * f0
    need_tau = math.tan(w * T / 2) / w
    a_need = 1 - math.exp(-need_tau / T)
    print(f"周期 {T*1000:5.0f} ms -> tau <= {need_tau*1000:6.1f} ms "
          f"-> alpha >= {a_need:.3f}   (当前 0.35)")

print()
print("=" * 74)
print("四、最小跟踪速度 60 counts/s 的代价")
print("=" * 74)
cpb = 1 / G
print(f"标定：1 με = {cpb:.1f} counts")
for v in (60, 90, 200, 350):
    print(f"速度 {v:4d} counts/s -> 力变化 {v*G*1000:6.2f} με/s -> "
          f"补 1 με 需 {cpb/v:5.2f} s")

print()
print("=" * 74)
print("五、限幅与死区的耦合（增益 -> 饱和偏差）")
print("=" * 74)
DOWN_GAIN, UP_GAIN = 90.0, 45.0
MAX_DOWN, MAX_UP = 350, 200
print(f"下压：增益 {DOWN_GAIN:.0f}，限幅 {MAX_DOWN} -> 偏差达 {MAX_DOWN/DOWN_GAIN:.2f} με 就饱和")
print(f"退让：增益 {UP_GAIN:.0f}，限幅 {MAX_UP} -> 偏差达 {MAX_UP/UP_GAIN:.2f} με 就饱和")
print(f"死区半宽 3 με -> 刚出带(偏差3)时：下压速度 {DOWN_GAIN*3:.0f}，退让速度 {UP_GAIN*3:.0f}")
print(f"                    满速退让需要偏差 {MAX_UP/UP_GAIN:.2f} με，即滤波应变到 {5+MAX_UP/UP_GAIN:.1f} με 才满速")

print()
print("=" * 74)
print("六、死区常量耦合检查（代码里是 4 个独立魔数）")
print("=" * 74)
CENTER, DB = 5.0, 3.0
print(f"代码：MIN=2 MAX=8 CENTER=5 DEADBAND=3  ->  实际半宽 = {(8-2)/2:.1f} με（与 DEADBAND 一致）")
print(f"但若目标力改成 10 με 而只改 CENTER：死区仍是 2~8，中心 5 -> 目标落在死区外，永远压不到")
for tgt in (5.0, 10.0, 20.0):
    lo, hi = 2.0, 8.0
    ok = lo <= tgt <= hi
    print(f"  目标 {tgt:5.1f} με -> 死区 2~8 {'在带内 OK' if ok else '不在带内，永远压不到！'}")
