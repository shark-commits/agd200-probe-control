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
from enum import Enum
import math
import statistics


class ProbeState(Enum):
    CLEAR = "confirmed_clear"
    APPROACH = "approach"
    CONTACT_CONFIRM = "contact_confirm"
    CONTACT = "contact"
    SEPARATION_CONFIRM = "separation_confirm"
    UNKNOWN = "unknown"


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
        self.window = [(t, v) for t, v in samples if t <= time_s]
        self.z0 = self.window[-1][1]
        self.t0 = self.window[-1][0]
        span = self.t0 - self.window[0][0]
        if span >= self.min_window_s:
            xs = [t - self.window[0][0] for t, _ in self.window]
            ys = [v for _, v in self.window]
            k = self._ols_slope(xs, ys)
            self.k0 = max(-self.max_rate_mv_s, min(self.max_rate_mv_s, k))
        else:
            self.k0 = 0.0
        return self.z0

    def update(self, time_s, input_mv, state):
        if self.z0 is None:
            raise RuntimeError("请先初始化")
        if not isinstance(state, ProbeState):
            raise ValueError("状态必须是 ProbeState")
        if not math.isfinite(time_s) or not math.isfinite(input_mv):
            raise ValueError("时间与输入必须有限")
        if time_s < self.t0:
            raise ValueError("时间不能倒退")

        if state is ProbeState.CLEAR:
            # 悬空：在滚动窗口内重新估计 Z0（窗口末值）与 k0（窗口斜率）。
            # 窗口最多保留 min_window_s 的样本，避免过老数据稀释新速率。
            self.window.append((time_s, input_mv))
            cutoff = time_s - self.min_window_s
            while len(self.window) > 2 and self.window[0][0] < cutoff:
                self.window.pop(0)
            span = time_s - self.window[0][0]
            self.z0 = input_mv
            self.t0 = time_s
            if span >= self.min_window_s:
                xs = [t - self.window[0][0] for t, _ in self.window]
                ys = [v for _, v in self.window]
                k = self._ols_slope(xs, ys)
                self.k0 = max(-self.max_rate_mv_s, min(self.max_rate_mv_s, k))
            predicting = False
        else:
            # 非 CLEAR：冻结参数，按线性模型外推，绝不读取 input_mv 更新参数
            predicting = True

        zero = self.z0 + self.k0 * (time_s - self.t0)
        signal = input_mv - zero
        return PredictResult(zero, input_mv, signal, -signal, self.k0, predicting)
