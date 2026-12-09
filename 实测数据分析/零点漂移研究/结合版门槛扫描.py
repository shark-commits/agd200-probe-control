# -*- coding: utf-8 -*-
"""结合版 max_slope_difference 门槛敏感性扫描。

只扫描前后半段斜率差上限，其余参数与结合版回放.py 一致。
不修改原回放脚本、模块或原始数据。关注 30 s 冻结窗口。
"""
import csv
import statistics
from pathlib import Path
import importlib.util

from hybrid_zero import HybridZero, ProbeState

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("baseline_replay", HERE / "模型离线回放.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

GATES = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0)
HORIZON = 30.0
NAMES = base.NAMES + ["影子模式_悬空零漂_刚开机_20261209_123518.csv"]


def run(name, gate):
    rows = base.load(name)
    initial = [r for r in rows if r["t_s"] <= 5]
    h = HybridZero(5, 1, 10, .5, gate, 1, 30, 3)
    h.initialize([r["input_mv"] for r in initial], initial[-1]["t_s"], ProbeState.CLEAR)
    for r in rows:
        if initial[-1]["t_s"] < r["t_s"] <= 30:
            h.update(r["t_s"], r["input_mv"], ProbeState.CLEAR)
    lock = h.previous_time
    fixed = h.anchor
    data = []
    for r in rows:
        if r["t_s"] <= lock:
            continue
        t = r["t_s"] - lock
        if t > HORIZON:
            break
        out = h.update(r["t_s"], r["input_mv"], ProbeState.CONTACT)
        data.append((r["input_mv"] - out.zero_mv, r["input_mv"] - fixed))
    if len(data) < 3:
        return None
    hres = [x[0] for x in data]
    fres = [x[1] for x in data]
    hrms = (statistics.fmean(x * x for x in hres)) ** .5
    frms = (statistics.fmean(x * x for x in fres)) ** .5
    return {
        "dataset": name,
        "gate": gate,
        "n": len(data),
        "trusted": h.trusted,
        "rate": h.rate,
        "fixed_rms": frms,
        "hybrid_rms": hrms,
        "gain_pct": 100.0 * (1 - hrms / frms) if frms else 0.0,
    }


def main():
    out = []
    for name in NAMES:
        for gate in GATES:
            r = run(name, gate)
            if r:
                out.append(r)
    path = HERE / "结合版门槛扫描指标.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        for r in out:
            w.writerow({k: (round(v, 6) if isinstance(v, float) else v)
                        for k, v in r.items()})
    print("已写", path, len(out), "组")

    # 按门槛汇总：通过数、平均增益
    print("\n%-6s %6s %10s %10s" % ("门槛", "通过数", "平均增益%", "通过段平均增益%"))
    for gate in GATES:
        g = [r for r in out if r["gate"] == gate]
        trusted = [r for r in g if r["trusted"]]
        avg = statistics.fmean([r["gain_pct"] for r in g]) if g else 0
        tavg = statistics.fmean([r["gain_pct"] for r in trusted]) if trusted else 0
        print("%-6.1f %6d %10.2f %10.2f" % (gate, len(trusted), avg, tavg))

    # 逐段看各门槛下的通过情况
    print("\n%-42s %s" % ("数据", " ".join("%5.1f" % g for g in GATES)))
    for name in NAMES:
        marks = []
        for gate in GATES:
            r = next((x for x in out if x["dataset"] == name and x["gate"] == gate), None)
            marks.append("  T  " if r and r["trusted"] else "  -  ")
        print("%-42s %s" % (name[:42], " ".join(marks)))


if __name__ == "__main__":
    main()
