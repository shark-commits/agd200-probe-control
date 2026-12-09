# -*- coding: utf-8 -*-
"""零点跟踪能力验证（修正版，严格因果）。

修正内容：
  1. 初始化时间取最后一个初始化样本时间戳；update 只处理严格晚于该时刻的样本，
     初始化样本不再重复进入算法。
  2. 恢复仿真同样修复初始化时序。
  3. 限速触发率用当前参数 rate，不用 max(RATES)；统计窗口与残差评价窗口一致。
  4. 增加 30 s 滚动残差斜率、局部最大跟踪误差、零点高频波动、突变恢复时间。
  5. 修正参数结论表述：限速低于实际漂移时成为瓶颈，τ 影响被压制；
     漂移接近/低于限速时 τ 仍起作用。

只使用 zero_compensation.py 原模块。全段拟合仅作离线评价参考，不喂给算法。
不修改模块、V5、V6、UPL 或原始 CSV。
"""
import csv
import math
import statistics
from pathlib import Path

from zero_compensation import ProbeState, ZeroCompensator

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "AGD200采集数据"

DATASETS = [
    ("刚启动", "悬空零漂_刚启动_20261207_194841.csv", 30),
    ("预热30分未调零", "预热30分钟后零漂_20261207_200209.csv", 30),
    ("调零后第1段", "调零后零点稳定性_20261207_202508.csv", 30),
    ("调零后第2段", "调零后零漂_第二段_20261207_204302.csv", 30),
    ("电阻桥盒第1段", "120欧电阻桥盒零漂_20261207_204823.csv", 30),
    ("电阻桥盒第2段", "120欧电阻桥盒零漂_第二段_20261207_205154.csv", 30),
    ("电阻桥盒第3段", "120欧电阻桥盒零漂_第三段_20261207_205629.csv", 30),
]
TAUS = (2.0, 5.0, 15.0)
RATES = (0.1, 1.0)
INIT_S = 5.0          # 初始化窗口秒数
SETTLE_S = 5.0        # 初始化后跳过的跟踪暂态秒数
ROLL_S = 30.0         # 滚动斜率窗口
HF_WINDOW_S = 10.0    # 零点高频波动参考窗口


def load(name):
    with (SOURCE / name).open(encoding="utf-8-sig", newline="") as f:
        rows = [{"t": float(r["t_s"]), "input": float(r["input_mv"])}
                for r in csv.DictReader(f)]
    t0 = rows[0]["t"]
    init_rows = [r for r in rows if r["t"] - t0 <= INIT_S]
    if len(init_rows) < 3:
        raise ValueError("%s 初始化样本不足" % name)
    return rows, init_rows


def ols(x, y):
    n = len(x)
    if n < 2:
        return 0.0
    xm, ym = statistics.fmean(x), statistics.fmean(y)
    den = sum((a - xm) ** 2 for a in x)
    if den == 0:
        return 0.0
    return sum((a - xm) * (b - ym) for a, b in zip(x, y)) / den


def replay(rows, init_rows, tau, rate):
    """严格因果回放：初始化只用 init_rows，update 只处理 init_time 之后的样本。"""
    init_values = [r["input"] for r in init_rows]
    init_time = init_rows[-1]["t"]
    tracker = ZeroCompensator(tau, rate)
    tracker.initialize(init_values, init_time, ProbeState.CLEAR)
    out = []
    for r in rows:
        if r["t"] <= init_time:      # 初始化样本不得重复进入 update
            continue
        res = tracker.update(r["t"], r["input"], ProbeState.CLEAR)
        out.append({"t": r["t"], "input": r["input"], "zero": res.zero_mv,
                    "resid": res.signal_mv, "tracking": res.tracking})
    return out, init_time


def fixed_replay(rows, init_rows):
    init_values = [r["input"] for r in init_rows]
    init_time = init_rows[-1]["t"]
    z = statistics.median(init_values)
    out = []
    for r in rows:
        if r["t"] <= init_time:
            continue
        out.append({"t": r["t"], "input": r["input"], "zero": z,
                    "resid": r["input"] - z, "tracking": False})
    return out, init_time


def hf_oscillation(out, window_s):
    """零点估计的高频波动：相对 window_s 移动中值的标准差（mV）。"""
    devs = []
    for i, o in enumerate(out):
        lo = o["t"] - window_s
        win = [x["zero"] for x in out[max(0, i - 200):i + 1] if x["t"] >= lo]
        if len(win) >= 3:
            devs.append(o["zero"] - statistics.median(win))
    return statistics.pstdev(devs) if len(devs) > 1 else 0.0


def metrics(rows, out, init_time, rate, fit_window_s):
    """全部评价只用严格因果产生的 out。全段拟合只作参考。"""
    t0 = rows[0]["t"]
    ref_slope = ols([r["t"] - t0 for r in rows], [r["input"] for r in rows])
    fit = [r for r in rows if r["t"] - t0 <= fit_window_s]
    ref_slope_window = ols([r["t"] - t0 for r in fit], [r["input"] for r in fit])

    ev_start = init_time + SETTLE_S
    ev = [o for o in out if o["t"] >= ev_start]
    if len(ev) < 3:
        return None
    tt = [o["t"] - ev_start for o in ev]
    resid = [o["resid"] for o in ev]
    resid_slope = ols(tt, resid)

    # 限速触发率：用当前 rate，评价窗口与残差一致
    rates = [abs(b["zero"] - a["zero"]) / (b["t"] - a["t"])
             for a, b in zip(ev, ev[1:]) if b["t"] > a["t"]]
    limited = sum(1 for x in rates if x >= rate - 1e-6)
    frac = 100.0 * limited / len(rates) if rates else 0.0

    # 30 s 滚动残差斜率
    roll = []
    sw = ev[0]["t"]
    while sw + ROLL_S <= ev[-1]["t"]:
        seg = [o for o in ev if sw <= o["t"] < sw + ROLL_S]
        if len(seg) >= 3:
            roll.append(ols([o["t"] - sw for o in seg], [o["resid"] for o in seg]))
        sw += ROLL_S

    # 局部最大跟踪误差：残差相对评价段中位数的最大偏离
    med = statistics.median(resid)
    max_err = max(abs(x - med) for x in resid)

    # 滞后：相对全段参考趋势（仅评价用）
    init_zero = statistics.median([r["input"] for r in rows
                                   if r["t"] <= init_time])
    ref_zero = [init_zero + ref_slope * (o["t"] - t0) for o in ev]
    lag = statistics.fmean([o["zero"] - z for o, z in zip(ev, ref_zero)])

    return {
        "ref_slope": ref_slope,
        "ref_slope_window": ref_slope_window,
        "resid_slope": resid_slope,
        "slope_reduction_pct": 100.0 * (1 - abs(resid_slope) / abs(ref_slope)) if ref_slope else 0.0,
        "resid_std": statistics.pstdev(resid),
        "zero_rate_mean": statistics.fmean(rates) if rates else 0.0,
        "zero_rate_max": max(rates, default=0.0),
        "rate_limited_frac": frac,
        "lag_vs_ref": lag,
        "roll30_slope_max_abs": max((abs(x) for x in roll), default=0.0),
        "roll30_slope_count": len(roll),
        "local_max_error": max_err,
        "zero_hf_std": hf_oscillation(ev, HF_WINDOW_S),
        "n_eval": len(ev),
    }


def recovery_sim(tau=5.0, rate=1.0):
    """状态序列恢复仿真（修正初始化时序）+ 突变阶跃段。"""
    dt = 0.1
    seq = []
    for i in range(100):    # CLEAR 初始化+跟踪 10 s
        seq.append((ProbeState.CLEAR, -60.0 - 0.1 * i * dt))
    for i in range(100):    # APPROACH 10 s
        seq.append((ProbeState.APPROACH, -70.0 - 0.1 * i * dt))
    for i in range(100):    # CONTACT 10 s
        seq.append((ProbeState.CONTACT, -110.0 - 0.05 * i * dt))
    for i in range(100):    # SEPARATION_CONFIRM 10 s
        seq.append((ProbeState.SEPARATION_CONFIRM, -110.0 - 0.1 * i * dt))
    for i in range(200):    # CLEAR 恢复 20 s
        seq.append((ProbeState.CLEAR, -120.0 + 0.05 * i * dt))
    for i in range(200):    # 突变测试：CLEAR 下输入阶跃 +10 mV
        step = 10.0 if i >= 20 else 0.0
        seq.append((ProbeState.CLEAR, -110.0 + step - 0.02 * i * dt))

    init_n = 50
    init_values = [v for _, v in seq[:init_n]]
    init_time = (init_n - 1) * dt
    tracker = ZeroCompensator(tau, rate)
    tracker.initialize(init_values, init_time, ProbeState.CLEAR)
    out = []
    for i, (st, v) in enumerate(seq):
        t = i * dt
        if t <= init_time:
            continue
        res = tracker.update(t, v, st)
        out.append({"t": t, "state": st.value, "input": v,
                    "zero": res.zero_mv, "tracking": res.tracking})
    return out, init_time


def step_recovery_times():
    """不同参数下，阶跃 +10 mV 后零点追平 90% 所需时间（合成，CLEAR 状态）。"""
    result = []
    for tau in TAUS:
        for rate in RATES:
            dt = 0.1
            tracker = ZeroCompensator(tau, rate)
            tracker.initialize([-100.0], 0.0, ProbeState.CLEAR)
            base = -100.0
            for i in range(1, 600):
                t = i * dt
                res = tracker.update(t, base + 10.0, ProbeState.CLEAR)
                if res.zero_mv >= base + 9.0:
                    result.append({"tau": tau, "rate": rate,
                                   "step_mv": 10.0, "t90_s": t})
                    break
            else:
                result.append({"tau": tau, "rate": rate,
                               "step_mv": 10.0, "t90_s": ""})
    return result


def main():
    all_metrics = []
    curves = {}
    for name, fname, fit_w in DATASETS:
        rows, init_rows = load(fname)
        curves[name] = {"rows": rows}
        fx, init_time = fixed_replay(rows, init_rows)
        fm = metrics(rows, fx, init_time, 0.0, fit_w)
        if fm:
            fm["rate_limited_frac"] = 0.0
            all_metrics.append({"dataset": name, "method": "fixed",
                                "tau": "", "rate": "", **fm})
        curves[name]["fixed"] = fx
        for tau in TAUS:
            for rate in RATES:
                out, init_time = replay(rows, init_rows, tau, rate)
                m = metrics(rows, out, init_time, rate, fit_w)
                if m:
                    all_metrics.append({"dataset": name, "method": "tracker",
                                        "tau": tau, "rate": rate, **m})
                curves[name]["t%.0f_r%.1f" % (tau, rate)] = out

    out_csv = HERE / "零点跟踪能力回放指标.csv"
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(all_metrics[0].keys()))
        w.writeheader()
        w.writerows(all_metrics)
    print("已写", out_csv)

    rec, init_t = recovery_sim()
    rec_csv = HERE / "零点跟踪恢复仿真.csv"
    with rec_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rec[0].keys()))
        w.writeheader()
        w.writerows(rec)
    print("已写", rec_csv)

    steps = step_recovery_times()
    step_csv = HERE / "零点突变恢复时间.csv"
    with step_csv.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(steps[0].keys()))
        w.writeheader()
        w.writerows(steps)
    print("已写", step_csv)

    print("%-16s %-10s %9s %9s %7s %8s %8s %8s" %
          ("数据", "方法", "参考斜率", "残余斜率", "削减%", "残差std", "限速%", "30s滚斜"))
    for m in all_metrics:
        if m["method"] == "fixed" or (m["tau"] == 5.0 and m["rate"] == 1.0):
            tag = "fixed" if m["method"] == "fixed" else "tau5 rate1"
            print("%-16s %-10s %+9.4f %+9.4f %6.1f %8.3f %7.1f %8.4f" %
                  (m["dataset"], tag, m["ref_slope"], m["resid_slope"],
                   m["slope_reduction_pct"], m["resid_std"],
                   m["rate_limited_frac"], m["roll30_slope_max_abs"]))
    print("\n阶跃 +10 mV 追平 90% 时间:")
    for s in steps:
        print("  tau=%.0f rate=%.1f -> %s s" % (s["tau"], s["rate"], s["t90_s"]))


if __name__ == "__main__":
    main()
