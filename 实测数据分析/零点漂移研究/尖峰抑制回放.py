# -*- coding: utf-8 -*-
"""尖峰抑制离线回放：V5 原始 CSV -> 滤波前后统计对比。

只处理信号，不连接控制器。阈值 J 由原始 CSV 的相邻差分布确定，
在脚本中显式列出，便于复核。输出 CSV 指标与说明。
"""
import csv
import statistics
from pathlib import Path

from spike_filter import SpikeFilter

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "AGD200采集数据"

# 四轮 V5 保持数据；文件名见 AGD200采集数据/
DATASETS = [
    ("30s重复1", "V5保持30秒_重复1_20261207_221437_145798.csv"),
    ("30s重复2", "V5保持30秒_重复2_20261207_221626_843554.csv"),
    ("30s原始", "V5静止工件保持30秒_20261207_215022_014683.csv"),
    ("20s原始", "V5静止工件接触保持_深探10000_20261207_214706_730554.csv"),
]
JUMP_MV = 25.0        # 由 p99.5 分布确定，见尖峰抑制回放说明.md
BAND = 6.0
TARGET = 50.0


def load(name):
    with (SOURCE / name).open(encoding="utf-8-sig", newline="") as f:
        return [{k: float(row[k]) for k in ("t_s", "input_mv", "drop_mv", "state",
                                            "inband_count", "stable")}
                for row in csv.DictReader(f)]


def stats(drops):
    n = len(drops)
    mean = statistics.fmean(drops)
    sd = statistics.pstdev(drops)
    inband = sum(1 for d in drops if TARGET - BAND <= d <= TARGET + BAND)
    return mean, sd, 100.0 * inband / n


def main():
    rows = []
    for label, name in DATASETS:
        recs = load(name)
        hold = [r for r in recs if r["state"] == 2.0]
        raw_in = [r["input_mv"] for r in hold]
        zero = hold[0]["input_mv"] + hold[0]["drop_mv"]   # 由首帧反推冻结零点
        raw_drop = [zero - v for v in raw_in]             # 等价原始压降

        f = SpikeFilter(JUMP_MV)
        f.initialize(raw_in[0])
        ctrl_in, drop_ctrl, dropped = [], [], 0
        for v in raw_in:
            res = f.update(v)
            ctrl_in.append(res.input_ctrl)
            drop_ctrl.append(zero - res.input_ctrl)
            if res.spike_dropped:
                dropped += 1

        m0, s0, b0 = stats(raw_drop)
        m1, s1, b1 = stats(drop_ctrl)
        # 响应延迟：原始序列中相邻差 > J 且下一帧回落的次数
        spikes_raw = sum(1 for i in range(1, len(raw_in) - 1)
                         if abs(raw_in[i] - raw_in[i-1]) > JUMP_MV
                         and abs(raw_in[i+1] - raw_in[i-1]) <= JUMP_MV)
        rows.append({
            "dataset": label, "n": len(hold), "zero": zero,
            "raw_std": s0, "ctrl_std": s1, "std_gain": s0 - s1,
            "raw_inband": b0, "ctrl_inband": b1, "inband_gain": b1 - b0,
            "dropped": dropped, "isolated_spikes": spikes_raw,
            "events": f.event_count, "jump_mv": JUMP_MV,
        })

    out = HERE / "尖峰抑制回放指标.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("已写", out)
    print("%-10s %6s %8s %8s %8s %8s %6s %6s" %
          ("数据", "n", "原始std", "控制std", "原始带内", "控制带内", "丢弃", "孤立尖峰"))
    for r in rows:
        print("%-10s %6d %8.2f %8.2f %7.1f%% %7.1f%% %6d %6d" %
              (r["dataset"], r["n"], r["raw_std"], r["ctrl_std"],
               r["raw_inband"], r["ctrl_inband"], r["dropped"], r["isolated_spikes"]))


if __name__ == "__main__":
    main()
