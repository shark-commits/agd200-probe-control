"""独立零点补偿器。外部负责确认机械状态，时间单位为秒，信号单位为 mV。"""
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
class ZeroResult:
    zero_mv: float
    signal_mv: float
    drop_mv: float
    tracking: bool


class ZeroCompensator:
    def __init__(self, tau_s, max_rate_mv_s):
        if not math.isfinite(tau_s) or tau_s <= 0:
            raise ValueError("时间常数必须为有限正数")
        if not math.isfinite(max_rate_mv_s) or max_rate_mv_s <= 0:
            raise ValueError("变化率上限必须为有限正数")
        self.tau_s = tau_s
        self.max_rate_mv_s = max_rate_mv_s
        self.zero_mv = None
        self.previous_time_s = None

    def initialize(self, samples, time_s, state):
        """使用确认悬空阶段的样本中位数初始化。"""
        if state is not ProbeState.CLEAR:
            raise ValueError("初始化需要确认悬空")
        values = list(samples)
        if not values or not all(math.isfinite(v) for v in values):
            raise ValueError("初始化样本必须为非空的有限数值")
        if not math.isfinite(time_s):
            raise ValueError("时间必须有限")
        self.zero_mv = statistics.median(values)
        self.previous_time_s = time_s
        return self.zero_mv

    def update(self, time_s, input_mv, state):
        """仅在确认悬空时更新。状态由调用者提供，不进行接触识别。"""
        if self.zero_mv is None:
            raise RuntimeError("请先初始化零点")
        if not isinstance(state, ProbeState):
            raise ValueError("必须提供有效的探头状态")
        if not math.isfinite(time_s) or not math.isfinite(input_mv):
            raise ValueError("时间和输入必须有限")
        if time_s < self.previous_time_s:
            raise ValueError("时间不能倒退")
        dt = time_s - self.previous_time_s
        if state is ProbeState.CLEAR:
            change = -math.expm1(-dt / self.tau_s) * (input_mv - self.zero_mv)
            limit = self.max_rate_mv_s * dt
            self.zero_mv += max(-limit, min(limit, change))
        self.previous_time_s = time_s
        signal = input_mv - self.zero_mv
        return ZeroResult(self.zero_mv, signal, -signal, state is ProbeState.CLEAR)
