"""Offline only. Cross-check the AGD200 snapshot, fault log and scope trace."""
import csv
import json
from pathlib import Path
from math import isfinite


def analyze(folder):
    path = Path(folder)
    def load(name):
        return json.loads((path/name).read_text(encoding="utf-8-sig"))
    d=load("snapshot_verify.json")
    snap=load("fault_snapshot.json")
    info=load("scope_status.json")
    hz=info["identity"]["CurrentLoopSampleRate"]
    s={int(i):int(v) for i,v in snap.items()}
    if any(int(d[f"AConFltSnapVal[{i}]"])!=s[i] for i in range(1,15)):
        raise ValueError("快照两次读取不一致")
    tag=int(d["AErrLog[1]"])
    if (tag>>24,tag & 0xffffff,int(d["AErrLog[2]"]))!=(1,1019,s[14]) or s[10]!=1019:
        raise ValueError("轴号、故障码或时间不匹配")
    if int(d["AUsrUnits"])!=65536 or int(d["AMaxVel"])<=0 or hz<=0:
        raise ValueError("速度单位或上限未核实")
    limit=int(d["AMaxVel"])*1.25
    header=load("scope_header.json")
    with (path/"scope.csv").open(encoding="utf-8-sig") as f:
        table=csv.DictReader(f)
        if table.fieldnames!=["t_s",*header["channels"]]:
            raise ValueError("通道不匹配")
        rows=[{k:float(v) for k,v in r.items()} for r in table]
    if (len(rows)!=header["RecLength"] or not rows or hz!=header["ControllerSampleRate"]
            or not all(isfinite(v) for r in rows for v in r.values())):
        raise ValueError("长度、采样频率或数值异常")
    dt=header["RecGap"]/hz
    if dt<=0 or any(abs(b["t_s"]-a["t_s"]-dt)>1e-8 for a,b in zip(rows,rows[1:])):
        raise ValueError("采样间隔异常")
    edges=[i for i in range(1,len(rows)) if rows[i-1]["AConFlt"]==0 and rows[i]["AConFlt"]==1019]
    result={"axis":"A","fault":1019,"uptime_s":s[14],"motion_stat":s[6],"motion_reason":s[13],
            "position_counts":s[7],"velocity_counts_s":s[8],"motor_current_raw":s[9],
            "controller_hz":hz,"equivalent_counts_per_cycle":s[8]/hz,
            "overspeed_threshold_if_settings_unchanged":limit,
            "above_threshold_pct":round(100*(abs(s[8])/limit-1),4),
            "scope_samples":len(rows),"scope_duration_ms":len(rows)*dt*1000,
            "scope_fault_onsets":edges,"disabled_entire_trace":all(r["AMotorOn"]==0 for r in rows),
            "scope_extrema":{k:[min(r[k] for r in rows),max(r[k] for r in rows)] for k in header["channels"]}}
    if not edges:
        result["interpretation"]="未捕获从无故障到 1019 的跃迁，禁止把这段数据当作故障发生波形"
    else:
        result["interpretation"]="检测到故障边沿，需对照位置、速度、电流及独立位移证据"
    return result


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    a=parser.parse_args()
    print(json.dumps(analyze(a.directory),ensure_ascii=False,indent=2))
