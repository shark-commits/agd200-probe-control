"""Offline comparison only. Run from any directory with the desktop data tree."""
import csv
import json
from pathlib import Path
from statistics import median

DATA = Path(__file__).resolve().parents[2] / "AGD200采集数据"
FOLDER = DATA / "Tap7105_静止边沿复核_20261229_185014"
FILES = [
    "扫描_20261205_171306.csv", "中位保持验证_20261205_171705.csv",
    "限位标定_上移确认_20261205_175754.csv", "限位脚本_双向小范围复测_20261205_181658.csv",
    "_备份_20261223_清理/Tap7103_空载行程-20000_20261223_190550_521358.csv",
    "_备份_20261223_清理/Tap7103_空载行程-20000_20261223_190522_509825.csv",
    "限位脚本_已知区间验证_20261205_181556.csv",
    "Tap7105_空载验证_20261229_182919/lift.csv",
]


def rows(path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def lift(name):
    a = rows(DATA / name)
    i = next(j for j, r in enumerate(a) if int(r["motion"]) > 0)
    time = "t_s" if "t_s" in a[i] else "segment_s"
    field = next(k for k in ("pos", "position_counts", "pos_est") if k in a[i])
    t = [float(r[time]) - float(a[i][time]) for r in a[i:]]
    if any(y <= x for x, y in zip(t, t[1:])):
        raise ValueError(name)
    w = [(s, int(r[field])) for s, r in zip(t, a[i:]) if s <= 1]
    z0 = w[0][1]
    dt = [y[0]-x[0] for x,y in zip(w,w[1:])]
    dz = [y[1]-x[1] for x,y in zip(w,w[1:])]
    j = dz.index(min(dz))
    summary = dict(source=name, position_field=field, full_second=t[-1]>=1,
                   samples=len(w), start=z0, last_s=round(w[-1][0],6),
                   first_up20_s=next((round(s,6) for s,z in w if z0-z>=20), None),
                   median_ms=round(median(dt)*1000,3),
                   from_s=round(w[j][0],6), to_s=round(w[j+1][0],6),
                   from_z=w[j][1], to_z=w[j+1][1], delta=dz[j],
                   interval_avg_counts_s=round(dz[j]/dt[j],1))
    return summary, w


def stationary(folder):
    h = json.loads((folder/"scope_header.json").read_text(encoding="utf8"))
    a = rows(folder/"scope.csv")
    if len(a)!=1600 or h["RecGap"]!=1 or h["ControllerSampleRate"]!=16384:
        raise ValueError("采样配置不匹配")
    for r in a:
        if any(float(r[k])!=v for k,v in dict(AMotorOn=0,AConFlt=1019,AVelRef=0,ACurrRef=0).items()):
            raise ValueError("状态不符")
    t = [float(r["t_s"])*1000 for r in a]
    if any(abs(y-x-1000/16384)>1e-6 for x,y in zip(t,t[1:])):
        raise ValueError("时间轴不连续")
    z = [float(r["APos"]) for r in a]
    v = [float(r["AVel[2]"]) for r in a]
    stats = dict(samples=len(a), span_ms=t[-1]-t[0], min_z=min(z), max_z=max(z),
                 positive=sum(x>0 for x in v), negative=sum(x<0 for x in v),
                 max_abs_v=max(map(abs,v)), pairs=len(a)-1,
                 mismatches=sum((y-x)*16384!=u for x,y,u in zip(z,z[1:],v[1:])),
                 vel_channels_differ=sum(float(r["AVel[1]"])!=u for r,u in zip(a,v)))
    return stats, t, z, v


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.sans-serif":["Microsoft YaHei"],"axes.unicode_minus":False})
    stats,t,z,v = stationary(FOLDER)
    runs = [lift(n) for n in FILES]
    print(stats)
    (FOLDER/"edge_stats.json").write_text(json.dumps(stats,indent=2),encoding="utf8")
    with (FOLDER/"lift_compare.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(runs[0][0]))
        writer.writeheader()
        for s,w in runs:
            writer.writerow(s)
            print(s["start"],s["full_second"],s["delta"],s["interval_avg_counts_s"])
    fig,(a,b,c)=plt.subplots(3,1,figsize=(11,8),height_ratios=[2,1,1],layout="constrained")
    for i,(s,w) in enumerate(runs):
        if not s["full_second"] and i!=7:
            continue
        label=["12/05 17:13","12/05 17:17","12/05 17:57","12/05 18:16","12/23 19:05 估算","","","12/29 提前停止"][i]
        a.plot([x for x,y in w],[s["start"]-y for x,y in w],label=f'{label}  起点 {s["start"]}',
               color=["#b33426","#e58a15","#853776","#15785f","#3176aa","","","#141820"][i],
               lw=2.4 if i==7 else 1.6,ls="--" if i==7 else "-")
    a.legend(fontsize=9,ncol=2,loc="upper left")
    a.set(title="起步首秒  |  主机记录，按首个非零运动状态对齐，各次指令及采样间隔不同",
          ylabel="相对上移量 (counts)",xlabel="时间 (s)",xlim=(0,1))
    b.step(t,z,where="post",color="#216883")
    b.set(title="12/29 失能静止复测  |  1019 已锁存，以下两图为同一次同步录波",ylabel="位置 (counts)",yticks=[-3,-2],ylim=(-3.35,-1.65))
    c.plot(t,v,color="#b33426",lw=.9)
    c.set(ylabel="原始速度 (counts/s)",yticks=[-16384,0,16384],xlabel="录波时间 (ms)")
    for ax in (a,b,c):
        ax.grid(alpha=.22)
        ax.margins(x=0)
    fig.savefig(FOLDER/"lift_review.png",dpi=145)
    plt.close(fig)


if __name__=="__main__":
    main()