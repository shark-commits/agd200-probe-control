# -*- coding: utf-8 -*-
"""比例漂移预测器（方案 A，独立模块）。

不修改冻结版 zero_compensation.py。只处理信号，不判断机械接触，
也不做安全保护。时间单位 s，信号单位 mV。

核心思想：
  - CLEAR 阶段估计零点 Z0 与漂移速率 k0；
  - 非 CLEAR 阶段（接近/接触/分离确认/未知）冻结参数，
    按线性模型外推 Z_est(t) = Z0 + k0·(t - t0)，
    外推只依赖 CLEAR 阶段获得的参数，不读取冻结期信号，
    因此不会把接触信号当漂移吸收。

与零宽补偿器共用 ProbeState 枚举，保持状态语义一致。
"""
from dataclasses import dataclass
import math
import statistics


from zero_compensation import ProbeState


@dataclass(frozen=True)
class PredictResult:
    zero_est_mv: float
    input_raw_mv: float
    signal_mv: float        # input - zero_est
    drop_mv: float          # zero_est - input，项目约定符号
    drift_rate_mv_s: float  # 当前使用的速率估计
    predicting: bool        # 本帧是否处于外推（冻结）状态


class DriftPredictor:
    def __init__(self, min_window_s, max_rate_mv_s):
        """min_window_s: 估计漂移速率所需最小悬空窗口秒数。
           max_rate_mv_s: 速率上限，防止噪声拟合成大斜率。"""
        if not math.isfinite(min_window_s) or min_window_s <= 0:
            raise ValueError("最小窗口必须为正有限值")
        if not math.isfinite(max_rate_mv_s) or max_rate_mv_s < 0:
            raise ValueError("速率上限必须为非负有限值")
        self.min_window_s = min_window_s
        self.max_rate_mv_s = max_rate_mv_s
        self.z0 = None
        self.k0 = None
        self.t0 = None
        self.window = []      # [(t, input)] 当前 CLEAR 连续窗口
        self.previous_time_s = None
        self.was_clear = False

    @staticmethod
    def _ols_slope(xs, ys):
        n = len(xs)
        if n < 2:
            return 0.0
        xm, ym = statistics.fmean(xs), statistics.fmean(ys)
        den = sum((x - xm) ** 2 for x in xs)
        if den == 0:
            return 0.0
        return sum((a - xm) * (b - ym) for a, b in zip(xs, ys)) / den

    def initialize(self, samples, time_s):
        """samples: [(t, input_mv)]，必须来自已确认悬空窗口。"""
        if not samples or len(samples) < 2:
            raise ValueError("初始化至少需要两个样本")
        if not all(math.isfinite(t) and math.isfinite(v) for t, v in samples):
            raise ValueError("初始化样本必须有限")
        if not math.isfinite(time_s):
            raise ValueError("时间必须有限")
        if any(t > time_s for t, _ in samples):
            raise ValueError("初始化样本不能晚于初始化时间")
        if any(b[0] <= a[0] for a, b in zip(samples, samples[1:])):
            raise ValueError("初始化样本时间必须严格递增")
        window = list(samples)
        cutoff = window[-1][0] - self.min_window_s
        while len(window) > 2 and window[1][0] <= cutoff:
            window.pop(0)
        span = window[-1][0] - window[0][0]
        rate = 0.0
        if span >= self.min_window_s:
            rate = self._ols_slope([t for t, _ in window], [v for _, v in window])
        self.window = window
        self.z0 = window[-1][1]
        self.t0 = window[-1][0]
        self.k0 = max(-self.max_rate_mv_s, min(self.max_rate_mv_s, rate))
        self.previous_time_s = time_s
        self.was_clear = True
        return self.z0

    def update(self, time_s, input_mv, state):
        if self.z0 is None:
            raise RuntimeError("请先初始化")
        if not isinstance(state, ProbeState):
            raise ValueError("状态必须是 ProbeState")
        if not math.isfinite(time_s) or not math.isfinite(input_mv):
            raise ValueError("时间与输入必须有限")
        if time_s < self.previous_time_s:
            raise ValueError("时间不能倒退")

        if state is ProbeState.CLEAR:
            if not self.was_clear:
                self.window = []
                self.k0 = 0.0
            if self.window and time_s == self.window[-1][0]:
                self.window[-1] = (time_s, input_mv)
            else:
                self.window.append((time_s, input_mv))
            cutoff = time_s - self.min_window_s
            # Retain the sample immediately before the boundary so irregular
            # sampling can provide at least the requested fitting duration.
            while len(self.window) > 2 and self.window[1][0] <= cutoff:
                self.window.pop(0)
            span = time_s - self.window[0][0]
            self.z0 = input_mv
            self.t0 = time_s
            if span >= self.min_window_s:
                xs = [t - self.window[0][0] for t, _ in self.window]
                ys = [v for _, v in self.window]
                rate = self._ols_slope(xs, ys)
                self.k0 = max(-self.max_rate_mv_s, min(self.max_rate_mv_s, rate))
            predicting = False
        else:
            predicting = True
        self.was_clear = state is ProbeState.CLEAR
        self.previous_time_s = time_s

        zero = self.z0 + self.k0 * (time_s - self.t0)
        signal = input_mv - zero
        return PredictResult(zero, input_mv, signal, -signal, self.k0, predicting)
