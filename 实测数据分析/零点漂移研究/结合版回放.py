"""离线对照：同一 CLEAR 准备期后比较三种冻结期估计。"""
import csv
import statistics
from pathlib import Path
import importlib.util

from hybrid_zero import HybridZero, ProbeState
from drift_predictor import DriftPredictor

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("baseline_replay", HERE / "模型离线回放.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def main():
    output = []
    names = base.NAMES + ["影子模式_悬空零漂_刚开机_20261209_123518.csv"]
    for name in names:
        rows = base.load(name)
        initial = [r for r in rows if r["t_s"] <= 5]
        h = HybridZero(5, 1, 10, .5, .1, 1, 30, 3)
        h.initialize([r["input_mv"] for r in initial], initial[-1]["t_s"], ProbeState.CLEAR)
        p = DriftPredictor(10, .5)
        p.initialize([(r["t_s"], r["input_mv"]) for r in initial], initial[-1]["t_s"])
        for r in rows:
            if r["t_s"] <= initial[-1]["t_s"] or r["t_s"] > 30:
                continue
            h.update(r["t_s"], r["input_mv"], ProbeState.CLEAR)
            p.update(r["t_s"], r["input_mv"], ProbeState.CLEAR)
        lock_time = h.previous_time
        fixed = h.anchor
        samples = []
        for r in rows:
            if r["t_s"] <= lock_time:
                continue
            hybrid = h.update(r["t_s"], r["input_mv"], ProbeState.CONTACT)
            pred = p.update(r["t_s"], r["input_mv"], ProbeState.CONTACT)
            samples.append((r["t_s"]-lock_time, r["input_mv"], fixed,
                            pred.zero_est_mv, hybrid.zero_mv))
        for horizon in (10, 30, 60):
            data = [row for row in samples if row[0] <= horizon]
            if not samples or samples[-1][0] < horizon or len(data) < 3:
                continue
            for index, method in ((2,"fixed"),(3,"proportional"),(4,"hybrid")):
                residual = [row[1] - row[index] for row in data]
                output.append(dict(dataset=name,method=method,horizon_s=horizon,
                                   samples=len(data),mean_residual_mv=statistics.fmean(residual),
                                   rms_residual_mv=(statistics.fmean(x*x for x in residual))**.5,
                                   std_residual_mv=statistics.pstdev(residual),
                                   final_residual_mv=residual[-1],
                                   hybrid_rate_trusted=h.trusted,hybrid_rate_mv_s=h.rate,
                                   proportional_rate_mv_s=p.k0))
    with (HERE/"结合版回放指标.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=output[0])
        writer.writeheader()
        writer.writerows(output)
    print("回放结果", len(output), "组")


if __name__ == "__main__":
    main()
