"""基于历史零漂与接触数据的离线回放，不连接控制器。"""
import csv
import math
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "AGD200采集数据"
NAMES = [
    "120欧电阻桥盒零漂_20261207_204823.csv",
    "120欧电阻桥盒零漂_第二段_20261207_205154.csv",
    "120欧电阻桥盒零漂_第三段_20261207_205629.csv",
    "悬空零漂_刚启动_20261207_194841.csv",
    "预热30分钟后零漂_20261207_200209.csv",
    "调零后零点稳定性_20261207_202508.csv",
    "调零后零漂_第二段_20261207_204302.csv",
]
CONTACT = "连接优化后闭环验证_修复PTP_20261206_220008.csv"
TAU = 5.0
RATE_CLEAR = 1.0
RATE_CONTACT = 0.05

def load(name):
    with (SOURCE / name).open(encoding="utf-8-sig", newline="") as f:
        return [{k: float(row[k]) for k in ("t_s", "input_mv", "state")} for row in csv.DictReader(f)]

def ols(x, y):
    xm, ym = statistics.fmean(x), statistics.fmean(y)
    denom = sum((a-xm)**2 for a in x)
    return sum((a-xm)*(b-ym) for a,b in zip(x,y))/denom

def linear_setup(rows, seconds):
    initial = [r for r in rows if r["t_s"] <= rows[0]["t_s"] + seconds]
    x = [r["t_s"]-rows[0]["t_s"] for r in initial]
    y = [r["input_mv"] for r in initial]
    k = ols(x,y)
    intercept = statistics.median(v-k*t for t,v in zip(x,y))
    return intercept,k

def replay(rows, baseline, slope, mode, gate):
    previous = rows[0]["t_s"]
    b = baseline
    output = []
    for i, row in enumerate(rows):
        t, y = row["t_s"], row["input_mv"]
        dt = t-previous
        if dt < 0:
            raise ValueError("时间倒退")
        previous = t
        clear = gate(i, row)
        if mode == "fixed":
            b = baseline
        elif mode == "linear":
            b = baseline + slope*(t-rows[0]["t_s"])
        else:
            # C reproduces the PC tracker's slow rate during contact.
            rate = RATE_CLEAR if clear else RATE_CONTACT
            if mode == "ungated" or clear:
                change = (1-math.exp(-dt/TAU))*(y-b)
                b += max(-rate*dt, min(rate*dt,change))
        output.append({"t_s":t,"input_mv":y,"estimate_mv":b,"compensated_drop_mv":b-y,
                       "state":row["state"],"clear_assumed":int(clear)})
    return output

def metrics(data):
    t = [r["t_s"] for r in data]
    v = [r["compensated_drop_mv"] for r in data]
    dt = [b["t_s"]-a["t_s"] for a,b in zip(data,data[1:])]
    rates = [abs(b["estimate_mv"]-a["estimate_mv"])/d for a,b,d in zip(data,data[1:],dt) if d>0]
    return {"n":len(v),"residual_slope_mv_s":ols(t,v),
            "population_std_mv":statistics.pstdev(v),
            "mean_abs_estimator_rate_mv_s":statistics.fmean(rates) if rates else 0,
            "max_abs_estimator_rate_mv_s":max(rates,default=0)}

def write_csv(path, rows):
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(key for row in rows for key in row)))
        w.writeheader()
        w.writerows(rows)

def main():
    all_metrics, full = [], []
    modes = ("fixed","linear","ungated","gated")
    for name in NAMES:
        rows = load(name)
        init = [r["input_mv"] for r in rows if r["t_s"] <= rows[0]["t_s"]+5]
        baseline = statistics.median(init)
        intercept,k = linear_setup(rows,30)
        for mode in modes:
            init_value = intercept if mode == "linear" else baseline
            trace = replay(rows,init_value,k,mode,lambda i,r: True)
            evaluate = [r for r in trace if r["t_s"] >= rows[0]["t_s"]+30]
            item = {"dataset":name,"scenario":"历史悬空后段","method":mode,**metrics(evaluate),
                    "linear_training_s":30,"baseline_init_s":5,"tau_s":TAU,
                    "clear_rate_limit_mv_s":RATE_CLEAR,"contact_rate_limit_mv_s":RATE_CONTACT}
            all_metrics.append(item)
            full.extend({"dataset":name,"method":mode,**r} for r in trace)

    rows = load(CONTACT)
    baseline = statistics.median([r["input_mv"] for r in rows if r["t_s"] <= rows[0]["t_s"]+5])
    intercept,k = linear_setup(rows,5)
    for mode in modes:
        # The first 5 seconds are an explicit free-air assumption, not independently verified.
        gate = lambda i,r: r["t_s"] <= rows[0]["t_s"]+5
        trace = replay(rows,intercept if mode=="linear" else baseline,k,mode,gate)
        hold = [r for r in trace if r["state"] == 2]
        values=[r["compensated_drop_mv"] for r in hold]
        reference=[r["input_mv"] for r in hold]
        item={"dataset":CONTACT,"scenario":"历史接触state=2","method":mode,**metrics(hold),
              "linear_training_s":5,"baseline_init_s":5,"tau_s":TAU,
              "clear_rate_limit_mv_s":RATE_CLEAR,"contact_rate_limit_mv_s":RATE_CONTACT,
              "hold_mean_drop_mv":statistics.fmean(values),
              "hold_span_drop_mv":max(values)-min(values),
              "baseline_change_hold_mv":hold[-1]["estimate_mv"]-hold[0]["estimate_mv"],
              "raw_input_span_mv":max(reference)-min(reference)}
        all_metrics.append(item)
        full.extend({"dataset":CONTACT,"method":mode,**r} for r in trace)

    injected=[]
    for name in NAMES[:3]:
        rows=load(name)
        baseline=statistics.median([r["input_mv"] for r in rows if r["t_s"]<=5])
        intercept,k=linear_setup(rows,30)
        changed=[dict(r, input_mv=r["input_mv"]-(20 if 40<=r["t_s"]<80 else 0)) for r in rows]
        # Synthetic gate is an oracle label: freeze on contact, resume after known removal.
        gate=lambda i,r: not (40<=r["t_s"]<80)
        for mode in modes:
            z=intercept if mode=="linear" else baseline
            original=replay(rows,z,k,mode,gate)
            modified=replay(changed,z,k,mode,gate)
            late=[b["compensated_drop_mv"]-a["compensated_drop_mv"]
                  for a,b in zip(original,modified) if 70<=a["t_s"]<80]
            release=[b["compensated_drop_mv"]-a["compensated_drop_mv"]
                     for a,b in zip(original,modified) if 90<=a["t_s"]<100]
            injected.append({"dataset":name,"method":mode,"injected_step_mv":20,
                             "late_contact_mean_response_mv":statistics.fmean(late),
                             "preserved_pct":100*statistics.fmean(late)/20,
                             "post_release_mean_difference_mv":statistics.fmean(release)})
    write_csv(HERE/"模型回放指标.csv",all_metrics)
    write_csv(HERE/"接触阶跃注入对照.csv",injected)
    write_csv(HERE/"模型回放曲线.csv",full)
    print("模型指标",len(all_metrics),"阶跃对照",len(injected),"曲线",len(full))
    assert all(abs(r["preserved_pct"]-100)<1e-8 for r in injected if r["method"] in ("fixed","linear","gated"))
    assert all(abs(r["baseline_change_hold_mv"])<1e-8 for r in all_metrics if r["scenario"]=="历史接触state=2" and r["method"] in ("fixed","gated"))

if __name__=="__main__":
    main()
