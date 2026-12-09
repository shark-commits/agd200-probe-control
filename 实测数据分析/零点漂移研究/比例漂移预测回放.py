# -*- coding: utf-8 -*-
"""比例漂移预测（方案 A）离线回放：七段零漂 + 12-09 实机数据。

与固定零点、冻结版 ZeroCompensator 对照。严格因果，不修改任何原模块。
"""
import csv
import statistics
from pathlib import Path

from drift_predictor import DriftPredictor, ProbeState
from zero_compensation import ZeroCompensator, ProbeState as ZeroState

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "AGD200采集数据"

DATASETS = [
    ("刚启动", "悬空零漂_刚启动_20261207_194841.csv"),
    ("预热30分", "预热30分钟后零漂_20261207_200209.csv"),
    ("调零后1", "调零后零点稳定性_20261207_202508.csv"),
    ("调零后2", "调零后零漂_第二段_20261207_204302.csv"),
    ("桥盒1", "120欧电阻桥盒零漂_20261207_204823.csv"),
    ("桥盒2", "120欧电阻桥盒零漂_第二段_20261207_205154.csv"),
    ("桥盒3", "120欧电阻桥盒零漂_第三段_20261207_205629.csv"),
    ("12-09刚开机", "影子模式_悬空零漂_刚开机_20261209_123518.csv"),
]
INIT_S = 5.0
SETTLE_S = 5.0
MIN_WINDOW = 3.0   # 5 s 采集实际跨度常为 4.9 s，窗口阈值留余量


def ols(x, y):
    n = len(x)
    if n < 2:
        return 0.0
    xm, ym = statistics.fmean(x), statistics.fmean(y)
    den = sum((a - xm) ** 2 for a in x)
    if den == 0:
        return 0.0
    return sum((a - xm) * (b - ym) for a, b in zip(x, y)) / den


def load(name):
    with (SOURCE / name).open(encoding="utf-8-sig", newline="") as f:
        return [{"t": float(r["t_s"]), "input": float(r["input_mv"])}
                for r in csv.DictReader(f)]


def main():
    rows_out = []
    for label, fname in DATASETS:
        recs = load(fname)
        t0 = recs[0]["t"]
        init = [(r["t"], r["input"]) for r in recs if r["t"] - t0 <= INIT_S]
        init_time = init[-1][0]
        ev_start = init_time + SETTLE_S
        ev = [r for r in recs if r["t"] >= ev_start]
        tt = [r["t"] - ev_start for r in ev]

        # 固定零点基准
        zfix = statistics.median([v for _, v in init])
        resid_fix = [r["input"] - zfix for r in ev]
        k_fix = ols(tt, resid_fix)

        # 比例外推和固定冻结使用同一接触门控。
        # 持续悬空跟踪单列，不能作为同门控条件的冻结对照。
        frozen = ZeroCompensator(5.0, 1.0)
        frozen.initialize([v for _, v in init], init_time, ZeroState.CLEAR)
        tracking = ZeroCompensator(5.0, 1.0)
        tracking.initialize([v for _, v in init], init_time, ZeroState.CLEAR)
        resid_frozen = []
        resid_tracking = []
        for r in recs:
            if r["t"] <= init_time:
                continue
            freeze_result = frozen.update(r["t"], r["input"], ZeroState.CONTACT)
            track_result = tracking.update(r["t"], r["input"], ZeroState.CLEAR)
            if r["t"] >= ev_start:
                resid_frozen.append(freeze_result.signal_mv)
                resid_tracking.append(track_result.signal_mv)
        k_zero = ols(tt, resid_frozen)
        k_tracking = ols(tt, resid_tracking)

        # 比例预测：模拟真实测量——初始化后进入冻结期，用 CLEAR 阶段估的
        # Z0/k0 外推，冻结期不读取输入更新参数。
        p = DriftPredictor(MIN_WINDOW, 1.0)
        p.initialize(init, init_time)
        resid_pred = []
        for r in ev:
            # 标记 CONTACT：冻结状态，只用外推
            resid_pred.append(p.update(r["t"], r["input"], ProbeState.CONTACT).signal_mv)
        k_pred = ols(tt, resid_pred)

        rows_out.append({
            "dataset": label,
            "fixed_slope": k_fix, "zero_slope": k_zero, "tracking_slope": k_tracking, "pred_slope": k_pred,
            "fixed_std": statistics.pstdev(resid_fix),
            "zero_std": statistics.pstdev(resid_frozen),
            "tracking_std": statistics.pstdev(resid_tracking),
            "pred_std": statistics.pstdev(resid_pred),
            "pred_rate_final": p.k0,
        })

    out = HERE / "比例漂移预测回放指标.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        for r in rows_out:
            w.writerow({k: ("%.6f" % v if isinstance(v, float) else v)
                        for k, v in r.items()})
    print("已写", out)
    print("%-14s %10s %10s %10s | %8s %8s %8s" %
          ("数据", "固定斜率", "冻结斜率", "预测斜率", "固定std", "冻结std", "预测std"))
    for r in rows_out:
        print("%-14s %+10.4f %+10.4f %+10.4f | %8.3f %8.3f %8.3f" %
              (r["dataset"], r["fixed_slope"], r["zero_slope"], r["pred_slope"],
               r["fixed_std"], r["zero_std"], r["pred_std"]))


if __name__ == "__main__":
    main()
