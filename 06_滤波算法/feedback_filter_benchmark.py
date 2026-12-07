"""Replay recorded AGD200 voltage through candidate causal filters. No device I/O."""
import argparse
import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import signal


@dataclass(frozen=True)
class Window:
    name: str
    pattern: str
    start: float
    stop: float


WINDOWS = (
    Window("1 kHz 悬空", "*LPF1kHz*211821.csv", 1, 10),
    Window("10 Hz 悬空复测", "*LPF10Hz_b*211913.csv", 1, 10),
    Window("空载", "*no_load*230454.csv", 1, 10),
    Window("0.5 g 带载", "*0.5g_on*225804.csv", 1, 10),
    Window("卸载前平台", "*3phase_signal*232359.csv", 44, 49),
    Window("卸载后平台", "*3phase_signal*232359.csv", 53, 68),
)
FILTERS = (
    "直通", "50 Hz 陷波 Q15", "50 Hz 陷波 Q30",
    "400 Hz 二阶低通", "300 Hz 二阶低通", "因果三点中值",
)


def read_voltage(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(line for line in file if not line.lstrip('"').startswith("#"))
        data = np.array([(float(row["t_s"]), float(row["mV"])) for row in rows])
    if len(data) < 2 or not np.isfinite(data).all() or np.any(np.diff(data[:, 0]) <= 0):
        raise ValueError(f"Invalid voltage recording: {path}")
    return data.T


def regularize(t, voltage, rate):
    """Use the most recent acquired sample at each tick. No future interpolation."""
    ticks = t[0] + np.arange(int((t[-1] - t[0]) * rate) + 1) / rate
    index = np.searchsorted(t, ticks, side="right") - 1
    age = ticks - t[index]
    # A prolonged gap must not turn a stale reading into evidence of low noise.
    stale = age > 0.010
    latest_stale = np.maximum.accumulate(np.where(stale, ticks, -np.inf))
    valid = ticks - latest_stale >= 0.5
    return ticks, voltage[index], valid


def filter_voltage(voltage, name, rate):
    if name == "直通":
        return voltage.copy()
    if name == "因果三点中值":
        padded = np.pad(voltage, (2, 0), mode="edge")
        return np.median(np.lib.stride_tricks.sliding_window_view(padded, 3), axis=1)
    if name.startswith("50"):
        q = int(name.split("Q")[1])
        numerator, denominator = signal.iirnotch(50, q, fs=rate)
        sos = signal.tf2sos(numerator, denominator)
    else:
        cutoff = int(name.split()[0])
        sos = signal.butter(2, cutoff, fs=rate, output="sos")
    initial = signal.sosfilt_zi(sos) * voltage[0]
    return signal.sosfilt(sos, voltage, zi=initial)[0]


def tone(t, voltage, frequency):
    phase = 2 * np.pi * frequency * (t - t[0])
    basis = np.column_stack((np.ones(len(t)), np.cos(phase), np.sin(phase)))
    _, real, imaginary = np.linalg.lstsq(basis, voltage, rcond=None)[0]
    return complex(real, -imaginary)


def synthetic_response(rate, name):
    t = np.arange(4 * rate) / rate
    response = []
    for frequency in (50, 150, 200):
        voltage = np.cos(2 * np.pi * frequency * t)
        settling = t >= 2
        output = filter_voltage(voltage, name, rate)
        ratio = tone(t[settling], output[settling], frequency) / tone(
            t[settling], voltage[settling], frequency
        )
        delay = -np.angle(ratio) / (2 * np.pi * frequency) * 1000 + 0.0
        response.append((abs(ratio), delay))
    step = (t >= 1).astype(float)
    output = filter_voltage(step, name, rate)
    crossings = [t[np.flatnonzero(output >= threshold)[0]] for threshold in (0.1, 0.5, 0.9)]
    step_midpoint = (crossings[1] - 1) * 1000
    rise_time = (crossings[2] - crossings[0]) * 1000
    pulse = np.zeros(len(t))
    pulse[rate] = 1
    single = np.max(np.abs(filter_voltage(pulse, name, rate)))
    pulse[rate + 1] = 1
    double = np.max(np.abs(filter_voltage(pulse, name, rate)))
    return response, step_midpoint, rise_time, single, double


def report(folder):
    lines = [
        "# AGD200 反馈滤波对照",
        "",
        "使用已有电压记录和合成输入。1 kHz 与 2 kHz 是假设的数字执行速率，实际控制器更新率另行确认。",
        "记录按时间戳做因果零阶保持，每个处理时刻只取当时已经收到的数据。直通基线使用同一时间网格。",
        "如果读数已超过 10 ms 未更新，将陈旧样点及随后 0.5 s 排除在稳态统计之外，滤波器仍连续回放。",
        "所有滤波器连续处理整段记录，稳态窗口仅用于计算指标。带载文件的应变仪档位未在文件头注明。",
        "",
        "| 记录 | 来源 | 评价窗口（s） | 最大记录间隔（ms） |",
        "|---|---|---:|---:|",
    ]
    datasets = {}
    for window in WINDOWS:
        matches = list(folder.glob(window.pattern))
        if len(matches) != 1:
            raise ValueError(f'Expected one file for {window.pattern} in {folder}; found {len(matches)}')
        path = matches[0]
        t, voltage = read_voltage(path)
        datasets[window] = t, voltage
        max_gap = np.max(np.diff(t)) * 1000
        lines.append(f"| {window.name} | {path.name} | {window.start}–{window.stop} | {max_gap:.2f} |")
    for rate in (1000, 2000):
        lines.extend((
            "", f"## {rate} Hz 数字速率", "",
            "单元格依次为稳态标准差、50 Hz 峰值幅度，单位均为 mV。", "",
            "| 方案 | " + " | ".join(window.name for window in WINDOWS) + " |",
            "|---|" + "---:|" * len(WINDOWS),
        ))
        grids = {window: regularize(*samples, rate) for window, samples in datasets.items()}
        unload_window = WINDOWS[-1]
        unload_t, unload_voltage, _ = grids[unload_window]
        transition = (unload_t >= 51.2) & (unload_t < 53)
        exclusions = []
        for window, (t, _, valid) in grids.items():
            window_mask = (t >= window.start) & (t < window.stop)
            exclusions.append(f"{window.name} {np.sum(window_mask & ~valid) / rate:.3f} s")
        transitions = []
        for name in FILTERS:
            cells = []
            for window, (t, voltage, valid) in grids.items():
                output = filter_voltage(voltage, name, rate)
                mask = (t >= window.start) & (t < window.stop) & valid
                if np.count_nonzero(mask) < 3:
                    raise ValueError(f"No usable window for {window.name}")
                cells.append(f"{output[mask].std():.3f} / {abs(tone(t[mask], output[mask], 50)):.3f}")
            lines.append("| " + " | ".join([name, *cells]) + " |")
            output = filter_voltage(unload_voltage, name, rate)
            transitions.append((name, output[transition].min(), output[transition].max()))
        lines.extend((
            "", "各窗口排除时长：" + "，".join(exclusions) + "。", "",
            "合成测试中的延迟是单频相位换算结果。上升与脉冲指标按数字采样点计算。",
            "三点中值的频率指标来自独立正弦试验，其结果可能随输入变化。", "",
            "| 方案 | 50 Hz 残留 | 150 Hz 幅值 / 延迟（ms） | 200 Hz 幅值 / 延迟（ms） | 阶跃 50% 延迟 / 10–90% 上升（ms） | 单点 / 两点脉冲残留 | 实录卸载过渡最小 / 最大（mV） |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ))
        for name, minimum, maximum in transitions:
            (f50, f150, f200), midpoint, rise, single, double = synthetic_response(rate, name)
            lines.append(
                f"| {name} | {f50[0]:.2%} | {f150[0]:.1%} / {f150[1]:.2f} | "
                f"{f200[0]:.1%} / {f200[1]:.2f} | {midpoint:.2f} / {rise:.2f} | "
                f"{single:.1%} / {double:.1%} | {minimum:.1f} / {maximum:.1f} |"
            )
    lines.extend((
        "", "## 联调选择", "",
        "首选 XL2102A 1 kHz 模拟低通档，AGD200 反馈直通。50 Hz 陷波保留为候选，仅在接触测量时确认音圈位置确实受 50 Hz 波动影响后再评估。",
        "400 Hz 数字低通压低部分宽带波动，也带来相位滞后。三点中值会让单点脉冲消失，但相邻两点同向偏离时仍可能完整通过。",
        "", "卸载过渡含机械操作和异常偏离。真实力阶跃、控制器闭环裕度及力标定不在本次测试范围。",
        "结论适用于选择联调基线，正式测量时以接触状态下音圈位置的稳定性和响应为准。",
    ))
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(__file__).resolve().parents[1] / "AGD200采集数据")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = report(args.data)
    if args.out:
        args.out.write_text(result, encoding="utf-8")
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
