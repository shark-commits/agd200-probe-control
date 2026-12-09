"""离线研究用：悬空限速零点跟踪，非悬空阶段有限外推。"""
from collections import deque
from dataclasses import dataclass
import math
import statistics

from zero_compensation import ProbeState, ZeroCompensator


@dataclass(frozen=True)
class HybridResult:
    zero_mv: float
    signal_mv: float
    drop_mv: float
    rate_mv_s: float
    rate_trusted: bool
    tracking: bool
    limited: bool


def slope(samples):
    mx = statistics.fmean(t for t, _ in samples)
    my = statistics.fmean(v for _, v in samples)
    denom = sum((t - mx) ** 2 for t, _ in samples)
    return sum((t - mx) * (v - my) for t, v in samples) / denom


class HybridZero:
    def __init__(self, tau_s, clear_rate_mv_s, window_s, max_rate_mv_s,
                 max_slope_difference, max_gap_s, max_horizon_s, max_offset_mv):
        vals = (tau_s, clear_rate_mv_s, window_s, max_gap_s, max_horizon_s)
        if any(not math.isfinite(v) or v <= 0 for v in vals):
            raise ValueError("时间和悬空跟踪速率必须为有限正数")
        vals = (max_rate_mv_s, max_slope_difference, max_offset_mv)
        if any(not math.isfinite(v) or v < 0 for v in vals):
            raise ValueError("限值必须为有限非负数")
        self.tracker = ZeroCompensator(tau_s, clear_rate_mv_s)
        self.window_s = window_s
        self.max_rate = max_rate_mv_s
        self.max_difference = max_slope_difference
        self.max_gap = max_gap_s
        self.max_horizon = max_horizon_s
        self.max_offset = max_offset_mv
        self.window = deque()
        self.previous_time = None
        self.was_clear = False
        self.rate = 0.0
        self.trusted = False
        self.anchor = None
        self.anchor_time = None
        self.last_estimate = None

    def initialize(self, samples, time_s, state):
        self.tracker.initialize(samples, time_s, state)
        self.previous_time = time_s
        self.was_clear = True
        self.rate = 0.0
        self.trusted = False
        self.window.clear()
        self.anchor = self.tracker.zero_mv
        self.anchor_time = time_s
        self.last_estimate = self.anchor

    def update(self, time_s, input_mv, state):
        if self.previous_time is None:
            raise RuntimeError("请先初始化")
        if not isinstance(state, ProbeState):
            raise ValueError("状态必须是 ProbeState")
        if not math.isfinite(time_s) or not math.isfinite(input_mv):
            raise ValueError("时间和输入必须有限")
        if time_s < self.previous_time:
            raise ValueError("时间不能倒退")
        dt = time_s - self.previous_time
        if state is ProbeState.CLEAR:
            if not self.was_clear or dt > self.max_gap:
                # Continue from the last bounded estimate, but require a new window.
                self.tracker.zero_mv = self.last_estimate
                self.tracker.previous_time_s = time_s
                self.window.clear()
                self.rate = 0.0
                self.trusted = False
            result = self.tracker.update(time_s, input_mv, state)
            if self.window and self.window[-1][0] == time_s:
                self.window[-1] = (time_s, input_mv)
            else:
                self.window.append((time_s, input_mv))
            cutoff = time_s - self.window_s
            while len(self.window) > 2 and self.window[1][0] <= cutoff:
                self.window.popleft()
            points = list(self.window)
            self.trusted = False
            self.rate = 0.0
            if len(points) >= 6 and points[-1][0] - points[0][0] >= self.window_s:
                midpoint = points[0][0] + (points[-1][0] - points[0][0]) / 2
                left = [p for p in points if p[0] <= midpoint]
                right = [p for p in points if p[0] >= midpoint]
                if len(left) >= 3 and len(right) >= 3:
                    rate = slope(points)
                    if abs(slope(left) - slope(right)) <= self.max_difference:
                        self.trusted = True
                        self.rate = max(-self.max_rate, min(self.max_rate, rate))
            self.anchor = result.zero_mv
            self.anchor_time = time_s
            zero = self.anchor
            limited = False
        else:
            elapsed = time_s - self.anchor_time
            offset = self.rate * min(elapsed, self.max_horizon)
            offset = max(-self.max_offset, min(self.max_offset, offset))
            zero = self.anchor + offset
            limited = elapsed > self.max_horizon or abs(self.rate * min(elapsed, self.max_horizon)) > self.max_offset
        self.previous_time = time_s
        self.was_clear = state is ProbeState.CLEAR
        signal = input_mv - zero
        self.last_estimate = zero
        return HybridResult(zero, signal, -signal, self.rate, self.trusted,
                            state is ProbeState.CLEAR, limited)
