"""状态门控离线仿真。标签来自合成场景，不使用真实接触判定。"""
import csv
import statistics

from zero_compensation import ProbeState, ZeroCompensator
from pathlib import Path

import importlib.util
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("baseline_replay", HERE / "模型离线回放.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

def event(t, amplitude, shape):
    if not 40 <= t < 80:
        return 0.0
    if shape == "step":
        return amplitude
    return amplitude * min((t-40)/20, 1)

def schedule(t, scenario, delay):
    # 接近及确认期间冻结。人工构造接触触发和机械分离许可。
    if scenario == "late_freeze":
        return not (40+delay <= t < 80+delay)
    if scenario == "early_resume":
        return not (40 <= t < 60)
    if scenario == "false_freeze":
        return not (25 <= t < 35 or 40 <= t < 80)
    return not (40 <= t < 80)

def simulate(rows, amp, shape, tau, rate, scenario, delay):
    baseline = statistics.median(r["input_mv"] for r in rows if r["t_s"] <= 5)
    tracker = ZeroCompensator(tau, rate)
    tracker.initialize([baseline], rows[0]["t_s"], ProbeState.CLEAR)
    out = []
    for r in rows:
        t = r["t_s"]
        y = r["input_mv"] - event(t, amp, shape)
        state = ProbeState.CLEAR if schedule(t, scenario, delay) else ProbeState.CONTACT
        result = tracker.update(t, y, state)
        out.append((t, result.zero_mv, result.drop_mv))
    return out

def avg(values):
    return statistics.fmean(values)

def main():
    results=[]
    for name in base.NAMES:
        rows=base.load(name)
        if rows[-1]["t_s"] < 100:
            continue
        for tau in (2.0,5.0,15.0):
            for rate in (0.1,1.0):
                for shape in ("step","ramp"):
                    for amplitude in (5.0,20.0):
                        ideal=simulate(rows,amplitude,shape,tau,rate,"ideal",0)
                        for scenario,delay in (("ideal",0),("late_freeze",0.5),
                                               ("late_freeze",2),("early_resume",0),
                                               ("false_freeze",0)):
                            observed=simulate(rows,amplitude,shape,tau,rate,scenario,delay)
                            no_event=simulate(rows,0,shape,tau,rate,scenario,delay)
                            event_window=[(x,y,z) for x,y,z in zip(observed,no_event,ideal)
                                          if 70<=x[0]<80]
                            after=[(x,z) for x,z in zip(observed,ideal) if 90<=x[0]<100]
                            retained=avg(x[2]-y[2] for x,y,z in event_window)
                            zero_error=avg(x[1]-z[1] for x,y,z in event_window)
                            after_error=avg(x[1]-z[1] for x,z in after)
                            results.append(dict(dataset=name,tau_s=tau,rate_mv_s=rate,
                                signal=shape,amplitude_mv=amplitude,scenario=scenario,
                                delay_s=delay,retained_mv=retained,retained_pct=100*retained/amplitude,
                                zero_error_vs_ideal_mv=zero_error,post_release_zero_error_mv=after_error))
    with (HERE/"门控延迟仿真指标.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    assert all(abs(x["retained_pct"]-100)<1e-8 for x in results if x["scenario"]=="ideal")
    print("仿真场景",len(results))

if __name__ == "__main__":
    main()
