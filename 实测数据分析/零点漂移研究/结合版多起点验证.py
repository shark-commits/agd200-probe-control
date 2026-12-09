# -*- coding: utf-8 -*-
"""结合版多冻结起点验证：同一记录换多个冻结起点，检验门槛改善能否重复。

准备期 20/25/30 s，冻结 30 s。对四个门槛统计通过窗口数、
平均/最差增益、恶化窗口数。不修改模块、原回放或原始数据。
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

NAMES = base.NAMES + ["影子模式_悬空零漂_刚开机_20261209_123518.csv"]
PREP_TIMES = (20.0, 25.0, 30.0)
HORIZON = 30.0
GATES = (0.2, 0.3, 0.5, 0.6, 0.8)


def run(name, prep, gate):
    rows = base.load(name)
    t0 = rows[0]["t_s"]
    init = [r for r in rows if r["t_s"] - t0 <= 5]
    h = HybridZero(5, 1, 10, .5, gate, 1, 30, 3)
    h.initialize([r["input_mv"] for r in init], init[-1]["t_s"], ProbeState.CLEAR)
    for r in rows:
        if init[-1]["t_s"] < r["t_s"] <= t0 + prep:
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
    if len(data) < 20:
        return None
    hrms = (statistics.fmean(x[0] ** 2 for x in data)) ** .5
    frms = (statistics.fmean(x[1] ** 2 for x in data)) ** .5
    gain = 100.0 * (1 - hrms / frms) if frms else 0.0
    return {"dataset": name, "prep_s": prep, "gate": gate,
            "n": len(data), "trusted": h.trusted, "rate": h.rate,
            "fixed_rms": frms, "hybrid_rms": hrms, "gain_pct": gain}


def main():
    out = []
    for name in NAMES:
        for prep in PREP_TIMES:
            for gate in GATES:
                r = run(name, prep, gate)
                if r:
                    out.append(r)
    path = HERE / "结合版多起点验证指标.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        for r in out:
            w.writerow({k: (round(v, 6) if isinstance(v, float) else v)
                        for k, v in r.items()})
    print("已写", path, len(out), "组\n")

    print("%-6s %8s %10s %10s %10s %10s" %
          ("门槛", "启用窗口", "平均增益%", "最差增益%", "恶化窗口", "最好增益%"))
    for gate in GATES:
        g = [r for r in out if r["gate"] == gate]
        trusted = [r for r in g if r["trusted"]]
        gains = [r["gain_pct"] for r in trusted]
        worse = sum(1 for x in gains if x < 0)
        print("%-6.1f %8d %10.2f %10.2f %10d %10.2f" %
              (gate, len(trusted), statistics.fmean(gains) if gains else 0,
               min(gains) if gains else 0, worse, max(gains) if gains else 0))

    print("\n=== 各门槛在三个准备期下的启用情况（T=启用，- =退回冻结）===")
    for name in NAMES:
        parts = []
        for gate in GATES:
            marks = []
            for prep in PREP_TIMES:
                r = next((x for x in out if x["dataset"] == name
                          and x["gate"] == gate and x["prep_s"] == prep), None)
                marks.append("T" if r and r["trusted"] else "-")
            parts.append("".join(marks))
        print("%-42s %s" % (name[:42], "  ".join("%.1f:%s" % (g, p)
                                                 for g, p in zip(GATES, parts))))


if __name__ == "__main__":
    main()
