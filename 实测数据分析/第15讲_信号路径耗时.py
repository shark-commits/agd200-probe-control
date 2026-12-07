# -*- coding: utf-8 -*-
"""信号路径逐段耗时：找出真正的瓶颈。"""
import math

print("=" * 78)
print("一、CMCU-06A 能改的两个关键参数（厂家资料）")
print("=" * 78)
print("  采样速率：10 / 40 / 640 / 1280 Hz 可选")
print("  波特率　：默认 9600，可改 2400 ~ 115200")
print()

print("=" * 78)
print("二、变送器采样率决定「数据多旧」——这是硬瓶颈")
print("=" * 78)
print(f"  {'采样率':>10} {'更新间隔':>12} {'数据平均年龄':>14} {'最坏年龄':>12}")
for fs in (10, 40, 640, 1280):
    T = 1.0 / fs
    print(f"  {fs:>8} Hz {T*1000:>10.2f} ms {T/2*1000:>12.2f} ms {T*1000:>10.2f} ms")

print()
print("  ★ 就算你 1 ms 读一次串口，只要变送器是 10 Hz，")
print("    读到的还是同一个值——数据 100 ms 才变一次。")
print()

print("=" * 78)
print("三、串口传输时间 vs 波特率")
print("=" * 78)
for baud in (9600, 19200, 38400, 57600, 115200):
    t = 17 * 10 / baud * 1000        # 8B请求 + 9B响应，8N1
    print(f"  {baud:>7} bps : {t:>6.2f} ms/次   理论上限 {1000/t:>6.0f} Hz")

print()
print("=" * 78)
print("四、现有 401 ms 延迟，逐段归属")
print("=" * 78)
seg_req, seg_resp, sleep1, sleep2 = 8.33, 9.38, 50.0, 100.0
tx = seg_req + seg_resp
sampling = 50.0      # 变送器 10 Hz 时的平均数据年龄（待确认默认值）
filt = 286.7         # alpha=0.35, T=173ms, 0.5Hz
real = 23.0          # 实测差值中的真实开销（含以太网+写文件）
rows = [
    ("变送器采样（按 10 Hz 估）", sampling, "改采样率→几乎为 0"),
    ("Modbus 传输", tx, "改 115200→1.5 ms"),
    ("Sleep(50)", sleep1, "删掉→0"),
    ("Sleep(100)", sleep2, "删掉→0"),
    ("真实开销（以太网+写盘）", real, "难压缩"),
    ("滤波等效延迟", filt, "T 变小→自动变小"),
]
tot = sum(r[1] for r in rows)
for name, v, how in rows:
    print(f"  {name:26s} {v:>7.1f} ms   {how}")
print(f"  {'合计':26s} {tot:>7.1f} ms")
print()

print("=" * 78)
print("五、全部改完之后能到哪")
print("=" * 78)
cases = [
    ("现状", 10, 9600, True, 0.173),
    ("只删两个 Sleep", 10, 9600, False, 0.0177),
    ("删 Sleep + 波特率 115200", 10, 115200, False, 0.0015),
    ("再改采样率 640 Hz", 640, 115200, False, 0.0015),
    ("再改采样率 1280 Hz", 1280, 115200, False, 0.0015),
]
print(f"  {'方案':30} {'周期':>9} {'采样延迟':>10} {'滤波延迟':>10} {'总延迟':>10}")
for label, fs, baud, keep_sleep, Tw in cases:
    Ts = max(1.0 / fs, 17 * 10 / baud)     # 受采样率和串口双重限制
    T = 0.173 if keep_sleep else Ts
    tau = -T / math.log(1 - 0.35)
    w = 2 * math.pi * 0.5
    tf = math.atan(w * tau) / w
    samp = 1.0 / fs / 2
    total = samp + tf + (0 if keep_sleep else 0.0015)
    print(f"  {label:30} {T*1000:>7.2f} ms {samp*1000:>8.2f} ms "
          f"{tf*1000:>8.2f} ms {total*1000:>8.2f} ms")

print()
print("=" * 78)
print("六、对照需求：2.1 ms")
print("=" * 78)
print("  640 Hz 采样 = 1.56 ms/点 → 满足 2.1 ms 需求")
print("  但要注意：串口 115200 一问一答 1.48 ms，两者差不多，")
print("  实际周期会是 1.5~3 ms 之间，仍在可用范围。")
