# -*- coding: utf-8 -*-
"""单点尖峰抑制器（离线研究版）。

按跳变检测 + 连续性确认工作，不使用低通滤波：
  - 当前值与最近有效值偏差 <= J：正常，直接接受。
  - 偏差 > J：进入候选，暂不交给控制器。
      连续 1 帧异常后恢复：判为孤立尖峰，丢弃该点。
      连续 >=2 帧异常：确认是真实变化，接受并更新有效值。
      连续 >=3 帧异常：接受并记录一次事件。

原始输入与控制输入分离，both 对外可见。时间单位 s，信号单位 mV。
本模块只处理信号，不判断机械接触，也不做安全保护。
"""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class SpikeResult:
    input_raw: float
    input_ctrl: float
    spike_flag: bool          # 本帧是否被判为异常候选
    spike_dropped: bool       # 本帧候选是否被丢弃
    streak: int               # 当前连续异常帧数
    event_count: int          # 累计连续>=3帧事件数


class SpikeFilter:
    def __init__(self, jump_mv):
        if not math.isfinite(jump_mv) or jump_mv <= 0:
            raise ValueError("跳变阈值必须为有限正数")
        self.jump_mv = jump_mv
        self.valid = None       # 最近一次被接受的有效输入
        self.streak = 0         # 相对 jump_base 的连续异常帧数
        self.jump_base = None   # 异常开始前的基准，用于锚定连续判定
        self.event_count = 0    # 连续>=3帧事件数（每次持续变化只记一次）
        self.event_logged = False  # 本轮持续变化是否已记过事件

    def initialize(self, input_raw):
        """用首帧原始值建立有效基准。"""
        if not math.isfinite(input_raw):
            raise ValueError("初始化输入必须有限")
        self.valid = input_raw
        self.streak = 0
        self.jump_base = None
        return self.valid

    def update(self, input_raw):
        if self.valid is None:
            raise RuntimeError("请先初始化尖峰抑制器")
        if not math.isfinite(input_raw):
            raise ValueError("输入必须有限")

        if self.streak == 0:
            if abs(input_raw - self.valid) <= self.jump_mv:
                self.valid = input_raw
                return SpikeResult(input_raw, input_raw, False, False, 0, self.event_count)
            # 第一帧异常：锚定异常前的基准，本帧不交给控制器
            self.jump_base = self.valid
            self.streak = 1
            self.event_logged = False
            return SpikeResult(input_raw, self.valid, True, True, 1, self.event_count)

        # 已在异常候选期：相对 jump_base 判断是否持续偏离
        if abs(input_raw - self.jump_base) > self.jump_mv:
            # 持续偏离 -> 确认是真实变化，接受
            self.valid = input_raw
            self.streak = min(self.streak + 1, 3)   # 封顶 3
            if self.streak >= 3 and not self.event_logged:
                self.event_count += 1
                self.event_logged = True
            return SpikeResult(input_raw, input_raw, True, False, self.streak, self.event_count)

        # 回到异常前基准：此前候选为孤立尖峰，恢复有效值
        self.valid = input_raw
        self.streak = 0
        self.jump_base = None
        self.event_logged = False
        return SpikeResult(input_raw, input_raw, False, False, 0, self.event_count)
