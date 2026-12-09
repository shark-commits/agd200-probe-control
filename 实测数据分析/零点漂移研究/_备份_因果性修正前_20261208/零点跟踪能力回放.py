# -*- coding: utf-8 -*-
"""零点跟踪能力独立验证：七段零漂数据 × 参数网格 + 状态门控恢复仿真。

与 V5 恒力回放完全分开。只使用 zero_compensation.py 原模块，不改它。
约束：
  - 各段独立初始化，不跨文件拼接；
  - 算法只用因果数据（当前及过去），离线拟合仅作评价参考，不喂给算法；
  - 不修改任何原始 CSV。
输出：指标 CSV、七段对照图、参数总览图、恢复仿真结果。
"""
import csv
import math
import statistics
from pathlib import Path

from zero_compensation import ProbeState, ZeroCompensator

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "AGD200采集数据"

# 七段零漂：名称、文件、初始化窗口秒数、线性参考拟合窗口秒数
DATASETS = [
    ("刚启动", "悬空零漂_刚启动_20261207_194841.csv", 5, 10),
    ("预热30分未调零", "预热30分钟后零漂_20261207_200209.csv", 5, 30),
    ("调零后第1段", "调零后零点稳定性_20261207_202508.csv", 5, 30),
    ("调零后第2段", "调零后零漂_第二段_20261207_204302.csv", 5, 30),
    ("电阻桥盒第1段", "120欧电阻桥盒零漂_20261207_204823.csv", 5, 30),
    ("电阻桥盒第2段", "120欧电阻桥盒零漂_第二段_20261207_205154.csv", 5, 30),
    ("电阻桥盒第3段", "120欧电阻桥盒零漂_第三段_20261207_205629.csv", 5, 30),
]
TAUS = (2.0, 5.0, 15.0)
RATES = (0.1, 1.0)
INIT_S = 5.0


def load(name, init_s):
    with (SOURCE / name).open(encoding="utf-8-sig", newline="") as f:
        rows = [{"t": float(r["t_s"]), "input": float(r["input_mv"])}
                for r in csv.DictReader(f)]
    t0 = rows[0]["t"]
    init = [r["input"] for r in rows if r["t"] - t0 <= init_s]
    if len(init) < 3:
        raise ValueError("%s 初始化样本不足" % name)
    return rows, init


def ols(x, y):
    n = len(x)
    xm, ym = statistics.fmean(x), statistics.fmean(y)
    den = sum((a - xm) ** 2 for a in x)
    if den == 0:
        return 0.0
    return sum((a - xm) * (b - ym) for a, b in zip(x, y)) / den


def replay(rows, init, tau, rate):
    """全段 CLEAR，因果跟踪。"""
    tracker = ZeroCompensator(tau, rate)
    tracker.initialize(init, rows[0]["t"], ProbeState.CLEAR)
    out = []
    for r in rows:
        res = tracker.update(r["t"], r["input"], ProbeState.CLEAR)
        out.append({"t": r["t"], "input": r["input"], "zero": res.zero_mv,
                    "resid": res.signal_mv, "tracking": res.tracking})
    return out


def fixed_replay(rows, init):
    z = statistics.median(init)
    return [{"t": r["t"], "input": r["input"], "zero": z,
             "resid": r["input"] - z, "tracking": False} for r in rows]


def metrics(rows, out, fit_window_s, post_init_s=5.0):
    """评价指标。全段线性拟合只作参考；残差统计在初始化后 post_init_s 起算。"""
    t0 = rows[0]["t"]
    # 全段拟合仅作离线评价参考，不喂给算法；短窗口斜率波动大，不用作参考。
    ref_slope = ols([r["t"] - t0 for r in rows], [r["input"] for r in rows])
    # 短窗口斜率单列，用于说明短窗估计的不稳定性
    fit = [r for r in rows if r["t"] - t0 <= fit_window_s]
    ref_slope_window = ols([r["t"] - t0 for r in fit], [r["input"] for r in fit])
    # 评价段：跳过初始化与跟踪暂态
    ev = [o for o in out if o["t"] - t0 >= INIT_S + post_init_s]
    tt = [o["t"] - t0 for o in ev]
    resid = [o["resid"] for o in ev]
    resid_slope = ols(tt, resid)
    rates = [abs(b["zero"] - a["zero"]) / (b["t"] - a["t"])
             for a, b in zip(out, out[1:]) if b["t"] > a["t"]]
    # 跟踪滞后：以参考趋势为真值，估计零点的平均偏差
    ref_zero = [statistics.median([r["input"] for r in rows if r["t"] - t0 <= INIT_S])
                + ref_slope * (o["t"] - t0) for o in ev]
    lag = statistics.fmean([o["zero"] - z for o, z in zip(ev, ref_zero)])
    return {
        "ref_slope": ref_slope,
        "ref_slope_window": ref_slope_window,
        "resid_slope": resid_slope,
        "slope_reduction_pct": 100.0 * (1 - abs(resid_slope) / abs(ref_slope)) if ref_slope else 0.0,
        "resid_std": statistics.pstdev(resid),
        "zero_rate_mean": statistics.fmean(rates) if rates else 0.0,
        "zero_rate_max": max(rates, default=0.0),
        "rate_limited_frac": 100.0 * sum(1 for x in rates if x >= max(RATES) - 1e-9) / len(rates) if rates else 0.0,
        "lag_vs_ref": lag,
        "n_eval": len(ev),
    }


def recovery_sim(tau=5.0, rate=1.0):
    """状态序列恢复仿真：CLEAR->APPROACH->CONTACT->SEPARATION_CONFIRM->CLEAR。

    用合成输入（缓慢漂移+接触阶跃+分离恢复），只验证门控是否正确冻结与恢复。
    接触真值由序列给定，不模拟真实接触检测。
    """
    dt = 0.1
    seq = []
    # 每段 (状态, 帧数, 输入生成规则)
    for i in range(100):    # CLEAR 10 s, 缓慢漂移
        seq.append((ProbeState.CLEAR, -60.0 - 0.1 * i * dt))
    for i in range(100):    # APPROACH 10 s, 继续漂移
        seq.append((ProbeState.APPROACH, -70.0 - 0.1 * i * dt))
    for i in range(100):    # CONTACT 10 s, 接触使输入下降 30 mV
        seq.append((ProbeState.CONTACT, -80.0 - 30.0 - 0.05 * i * dt))
    for i in range(100):    # SEPARATION_CONFIRM 10 s, 已分离但不允许更新
        seq.append((ProbeState.SEPARATION_CONFIRM, -110.0 - 0.1 * i * dt))
    for i in range(200):    # CLEAR 20 s, 恢复跟踪
        seq.append((ProbeState.CLEAR, -120.0 + 0.05 * i * dt))

    tracker = ZeroCompensator(tau, rate)
    tracker.initialize([v for st, v in seq[:50]], 0.0, ProbeState.CLEAR)
    out = []
    for i, (st, v) in enumerate(seq):
        res = tracker.update(i * dt, v, st)
        out.append({"t": i * dt, "state": st.value, "input": v,
                    "zero": res.zero_mv, "tracking": res.tracking})
    return out


def main():
    all_metrics = []
    curves = {}
    for name, fname, init_frames, fit_w in DATASETS:
        rows, init = load(fname, init_s=INIT_S)
        curves[name] = {"rows": rows}
        # 固定基准
        fx = fixed_replay(rows, init)
        fm = metrics(rows, fx, fit_w)
        all_metrics.append({"dataset": name, "method": "fixed",
                            "tau": "", "rate": "", **fm})
        curves[name]["fixed"] = fx
        for tau in TAUS:
            for rate in RATES:
                out = replay(rows, init, tau, rate)
                m = metrics(rows, out, fit_w)
                all_metrics.append({"dataset": name, "method": "tracker",
                                    "tau": tau, "rate": rate, **m})
                curves[name]["t%.0f_r%.1f" % (tau, rate)] = out

    out_csv = HERE / "零点跟踪能力回放指标.csv"
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(all_metrics[0].keys()))
        w.writeheader()
        w.writerows(all_metrics)
    print("已写", out_csv)

    rec = recovery_sim()
    rec_csv = HERE / "零点跟踪恢复仿真.csv"
    with rec_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rec[0].keys()))
        w.writeheader()
        w.writerows(rec)
    print("已写", rec_csv)

    # 汇总打印：只看最关心的问题——不同漂移速率下能跟到什么程度
    print("%-16s %-12s %9s %9s %8s %8s %7s" %
          ("数据", "方法", "参考斜率", "残余斜率", "削减%", "残差std", "滞后"))
    for m in all_metrics:
        if m["method"] == "fixed" or (m["tau"] == 5.0 and m["rate"] == 1.0):
            tag = "fixed" if m["method"] == "fixed" else "tau5 rate1"
            print("%-16s %-12s %+9.4f %+9.4f %7.1f %8.3f %+7.2f" %
                  (m["dataset"], tag, m["ref_slope"], m["resid_slope"],
                   m["slope_reduction_pct"], m["resid_std"], m["lag_vs_ref"]))


if __name__ == "__main__":
    main()
