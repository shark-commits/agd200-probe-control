# -*- coding: utf-8 -*-
"""零点补偿在 V5 原始 CSV 上的三组对照回放（A 原始冻结 / B 动态 / C 理想参考）。

只做离线信号处理，不改 V5、UPL 或原始 CSV。
所有组使用相同原始数据、相同时间轴、相同门控区间。

门控区间（由 CSV 的 phase/state 与位置定义）：
  - trial/state=0 首帧：确认悬空，允许初始化
  - trial/state=1：自动接近，冻结
  - trial/state=2：恒力保持，冻结
  - return/state=0 且未回到起点：正在回撤，冻结
  - return/state=0 且回到起点附近：确认机械分离，允许更新

状态映射来自 zero_compensation.ProbeState，模块本身不修改。
"""
import csv
import math
import statistics
from pathlib import Path

from zero_compensation import ProbeState, ZeroCompensator

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "AGD200采集数据"

DATASETS = [
    ("30s重复1", "V5保持30秒_重复1_20261207_221437_145798.csv"),
    ("30s重复2", "V5保持30秒_重复2_20261207_221626_843554.csv"),
    ("30s原始", "V5静止工件保持30秒_20261207_215022_014683.csv"),
    ("20s原始", "V5静止工件接触保持_深探10000_20261207_214706_730554.csv"),
]
TAU = 5.0
RATE = 1.0                 # 悬空跟踪速率上限 mV/s
TARGET = 50.0
BAND = 6.0
START_TOL = 30.0           # 回到起点判定容差 counts
SETTLE_N = 3               # 连续 N 帧在起点附近算确认分离


def load(name):
    with (SOURCE / name).open(encoding="utf-8-sig", newline="") as f:
        rows = []
        for r in csv.DictReader(f):
            rows.append({
                "t": float(r["t_s"]), "pos": float(r["pos"]),
                "input": float(r["input_mv"]), "drop": float(r["drop_mv"]),
                "state": int(r["state"]), "phase": r["phase"],
            })
        return rows


def gate_states(rows):
    """按 phase/state 与位置生成每帧的 ProbeState，以及悬空初始化窗口。"""
    start_pos = rows[0]["pos"]
    out = []
    clear_idx = []
    near = 0
    for i, r in enumerate(rows):
        if r["phase"] == "trial" and r["state"] == 0:
            st = ProbeState.CLEAR
        elif r["phase"] == "trial" and r["state"] == 1:
            st = ProbeState.APPROACH
        elif r["phase"] == "trial" and r["state"] == 2:
            st = ProbeState.CONTACT
        else:  # return
            if abs(r["pos"] - start_pos) <= START_TOL:
                near += 1
            else:
                near = 0
            st = ProbeState.CLEAR if near >= SETTLE_N else ProbeState.SEPARATION_CONFIRM
        out.append(st)
        if st is ProbeState.CLEAR:
            clear_idx.append(i)
    return out, clear_idx


def drop_stats(drops):
    n = len(drops)
    m = statistics.fmean(drops)
    sd = statistics.pstdev(drops)
    inband = sum(1 for d in drops if TARGET - BAND <= d <= TARGET + BAND)
    return {"mean": m, "std": sd, "inband": 100.0 * inband / n,
            "bias": m - TARGET}


MIN_INIT_SAMPLES = 5      # 初始化所需最少连续悬空样本


def replay_one(name, rows):
    states, clear_idx = gate_states(rows)
    # 初始化窗口：从首帧起、第一次离开 CLEAR 之前的连续样本。
    # 禁止使用回程确认分离后的 CLEAR 样本，避免未来数据泄漏。
    init_vals = []
    for r, st in zip(rows, states):
        if st is not ProbeState.CLEAR:
            break
        init_vals.append(r["input"])
    init_valid = len(init_vals) >= MIN_INIT_SAMPLES
    zero_init = statistics.median(init_vals) if init_vals else None
    actual_zero = rows[0]["input"] + rows[0]["drop"]   # CSV 记录的冻结零点

    # ---- A 组：原始冻结零点 ----
    a_drop = [actual_zero - r["input"] for r in rows]
    a_zero = [actual_zero] * len(rows)

    # ---- B 组：动态零点补偿（模块不改）----
    # 初始化不足时不强行估计：B 组置为无效，避免用不可靠基准产生误导结果。
    if init_valid:
        tracker = ZeroCompensator(TAU, RATE)
        tracker.initialize(init_vals, rows[0]["t"], ProbeState.CLEAR)
        b_drop, b_zero = [], []
        for r, st in zip(rows, states):
            res = tracker.update(r["t"], r["input"], st)
            b_zero.append(res.zero_mv)
            b_drop.append(res.drop_mv)
    else:
        b_drop, b_zero = None, None

    # ---- C 组：理想零点参考（理论上限，不可实现）----
    # 悬空窗口用该窗口原始值的中位数（视为无噪声真值），其余时段冻结。
    # 回程确认分离后再用对应窗口的中位数刷新。
    # 同样要求初始窗口有效，否则不计算。
    if init_valid:
        c_zero = []
        c_ref = zero_init
        window = []
        for i, (r, st) in enumerate(zip(rows, states)):
            if st is ProbeState.CLEAR:
                window.append(r["input"])
                c_ref = statistics.median(window)
            else:
                window = []
            c_zero.append(c_ref)
        c_drop = [z - r["input"] for z, r in zip(c_zero, rows)]
    else:
        c_zero, c_drop = None, None

    # 分段统计
    hold_idx = [i for i, r in enumerate(rows)
                if r["phase"] == "trial" and r["state"] == 2]
    approach_idx = [i for i, r in enumerate(rows)
                    if r["phase"] == "trial" and r["state"] == 1]
    ret_idx = [i for i, r in enumerate(rows) if r["phase"] == "return"]

    def pick(arr, idx):
        return [arr[i] for i in idx]

    # 接触瞬间偏差：进入保持首帧的压降与目标之差
    contact_drop = {"A": a_drop[hold_idx[0]]}
    if init_valid:
        contact_drop["B"] = b_drop[hold_idx[0]]
        contact_drop["C"] = c_drop[hold_idx[0]]

    # 零点变化速率（允许更新的窗口内）
    clear_rates = {}
    for label, zs in (("A", a_zero), ("B", b_zero), ("C", c_zero)):
        if zs is None:
            clear_rates[label] = None
            continue
        if len(clear_idx) >= 2:
            dt = rows[clear_idx[-1]]["t"] - rows[clear_idx[0]]["t"]
            clear_rates[label] = (zs[clear_idx[-1]] - zs[clear_idx[0]]) / dt if dt > 0 else 0.0
        else:
            clear_rates[label] = 0.0

    # 保持阶段压降统计
    stats = {"A": drop_stats(pick(a_drop, hold_idx))}
    if init_valid:
        stats["B"] = drop_stats(pick(b_drop, hold_idx))
        stats["C"] = drop_stats(pick(c_drop, hold_idx))

    # 悬空段信号波动（仅用初始连续悬空窗口，不用回程样本）
    init_idx = list(range(len(init_vals)))
    air_std = {}
    for label, zs in (("A", a_zero), ("B", b_zero), ("C", c_zero)):
        if zs is None:
            air_std[label] = None
            continue
        seg = [rows[i]["input"] - zs[i] for i in init_idx]
        air_std[label] = statistics.pstdev(seg) if len(seg) > 1 else 0.0

    # 门控核验：保持阶段 B 的零点是否完全冻结
    hold_frozen = None
    if init_valid:
        hold_zero_b = pick(b_zero, hold_idx)
        hold_frozen = max(hold_zero_b) - min(hold_zero_b) == 0

    return {
        "name": name, "n": len(rows), "zero_init": zero_init,
        "actual_zero": actual_zero, "init_valid": init_valid,
        "n_init": len(init_vals), "n_clear": len(clear_idx),
        "n_hold": len(hold_idx), "n_return": len(ret_idx),
        "stats": stats, "contact_drop": contact_drop,
        "clear_rates": clear_rates, "air_std": air_std,
        "hold_zero_frozen": hold_frozen,
        "curves": {"t": [r["t"] for r in rows], "a_zero": a_zero,
                   "b_zero": b_zero, "c_zero": c_zero,
                   "a_drop": a_drop, "b_drop": b_drop, "c_drop": c_drop,
                   "state": states},
    }


def main():
    results = []
    for name, f in DATASETS:
        results.append(replay_one(name, load(f)))

    out = HERE / "零点补偿V5回放指标.csv"
    def fmt(v, spec):
        return "" if v is None else spec % v

    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["dataset", "group", "init_valid", "n_init", "zero_init",
                    "actual_zero", "n_clear", "n_hold", "n_return",
                    "hold_mean", "hold_std", "hold_inband", "hold_bias",
                    "contact_drop", "clear_rate", "air_std", "hold_zero_frozen"])
        for r in results:
            for g in ("A", "B", "C"):
                s = r["stats"].get(g)
                w.writerow([r["name"], g, r["init_valid"], r["n_init"],
                            fmt(r["zero_init"], "%.2f"),
                            fmt(r["actual_zero"], "%.2f"),
                            r["n_clear"], r["n_hold"], r["n_return"],
                            fmt(s["mean"], "%.3f") if s else "INVALID",
                            fmt(s["std"], "%.3f") if s else "INVALID",
                            fmt(s["inband"], "%.2f") if s else "INVALID",
                            fmt(s["bias"], "%.3f") if s else "INVALID",
                            fmt(r["contact_drop"].get(g), "%.2f"),
                            fmt(r["clear_rates"].get(g), "%.4f"),
                            fmt(r["air_std"].get(g), "%.3f"),
                            r["hold_zero_frozen"] if g == "B" and r["hold_zero_frozen"] is not None else ""])
    print("已写", out)

    print("%-10s %3s %6s %9s %8s %9s %10s" %
          ("数据", "组", "初始化", "保持均值", "std", "带内%", "接触压降"))
    for r in results:
        for g in ("A", "B", "C"):
            s = r["stats"].get(g)
            if not s:
                print("%-10s %3s %6s  %s" % (r["name"], g, "无效", "初始化窗口不足，不计算"))
                continue
            print("%-10s %3s %6s %9.2f %8.2f %9.1f %10.1f" %
                  (r["name"], g, "%d帧" % r["n_init"] if r["init_valid"] else "无效",
                   s["mean"], s["std"], s["inband"], r["contact_drop"][g]))
        print("  B组保持期零点冻结: %s" % r["hold_zero_frozen"])


if __name__ == "__main__":
    main()
