"""审计指定目录中的 CSV，保留源文件并生成可追溯的统一表。"""
import csv
import hashlib
import math
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "AGD200采集数据"
OUTPUT = Path(__file__).resolve().parent
FIELDS = ["source_file", "source_line", "category", "time_s", "input_mv",
          "input_source_field", "zero_mv", "drop_mv", "pos_counts", "state_raw",
          "phase_raw", "read_ms", "field_time_offsets_s"]

def number(value):
    try:
        val = float(value)
        return val if math.isfinite(val) else None
    except (ValueError, TypeError):
        return None

def category(name):
    if "120欧电阻桥盒零漂" in name:
        return "A_电阻桥"
    if any(x in name for x in ("悬空零漂", "预热30分钟后零漂", "调零后零", "悬空噪声")):
        return "B_悬空"
    if any(x in name for x in ("扫描_", "手摇", "接触", "恒力闭环", "三段加载", "砝码")):
        return "C_接触或扫描_待核对"
    return "未分类"

def slope(xs, ys):
    if len(xs) < 3:
        return None, None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    xx = sum((x-mx)**2 for x in xs)
    yy = sum((y-my)**2 for y in ys)
    xy = sum((x-mx)*(y-my) for x,y in zip(xs,ys))
    if not xx:
        return None, None
    return xy/xx, xy**2/(xx*yy) if yy else None

def empty(value):
    return "" if value is None else value

audit = []
segments = []
paths = sorted(SOURCE.glob("*.csv"))
with (OUTPUT / "统一数据.csv").open("w", encoding="utf-8-sig", newline="") as result:
    writer = csv.DictWriter(result, fieldnames=FIELDS)
    writer.writeheader()
    for path in paths:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        cat = category(path.name)
        timestamps, values, positions = [], [], []
        n = invalid_time = invalid_input = missing_zero = missing_drop = 0
        states, phases = Counter(), Counter()
        input_field = ""
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = None
            for row in reader:
                if not row or not row[0].strip() or row[0].lstrip().startswith("#"):
                    continue
                header = [c.strip() for c in row]
                break
            if header is None:
                audit.append({"file":path.name,"category":cat,"sha256":sha,"error":"缺少表头"})
                continue
            for candidate in ("input_mv", "mV", "mV_at_5.86"):
                if candidate in header:
                    input_field = candidate
                    break
            for row in reader:
                if not row or not row[0].strip() or row[0].lstrip().startswith("#"):
                    continue
                data = dict(zip(header,row))
                n += 1
                t = number(data.get("t_s"))
                v = number(data.get(input_field))
                pos = number(data.get("pos",data.get("position_counts")))
                invalid_time += t is None
                invalid_input += v is None
                missing_zero += number(data.get("zero_mv")) is None
                missing_drop += number(data.get("drop_mv")) is None
                if data.get("state","") != "":
                    states[data["state"]] += 1
                if data.get("phase","") != "":
                    phases[data["phase"]] += 1
                if t is not None and v is not None:
                    timestamps.append(t)
                    values.append(v)
                if pos is not None:
                    positions.append(pos)
                writer.writerow({"source_file":path.name,"source_line":reader.line_num,
                                 "category":cat,"time_s":empty(t),"input_mv":empty(v),
                                 "input_source_field":input_field,
                                 "zero_mv":data.get("zero_mv",""),"drop_mv":data.get("drop_mv",""),
                                 "pos_counts":empty(pos),"state_raw":data.get("state",""),
                                 "phase_raw":data.get("phase",""),"read_ms":data.get("read_ms",""),
                                 "field_time_offsets_s":""})
        dt = [b-a for a,b in zip(timestamps,timestamps[1:])]
        k, r2 = slope(timestamps, values)
        diffs = [v2-v1 for v1,v2 in zip(values,values[1:])]
        entry = {"file":path.name,"category":cat,"sha256":sha,"columns":" | ".join(header),
                 "rows":n,"input_field":input_field,"valid_time_input":len(values),
                 "invalid_time":invalid_time,"invalid_input":invalid_input,"missing_zero":missing_zero,
                 "missing_drop":missing_drop,"t_first_s":timestamps[0] if timestamps else "",
                 "t_last_s":timestamps[-1] if timestamps else "",
                 "dt_median_s":statistics.median(dt) if dt else "",
                 "dt_max_s":max(dt) if dt else "","dt_nonpositive":sum(x<=0 for x in dt),
                 "input_mean_mv":statistics.fmean(values) if values else "",
                 "input_population_std_mv":statistics.pstdev(values) if values else "",
                 "input_min_mv":min(values) if values else "","input_max_mv":max(values) if values else "",
                 "input_ols_slope_mv_s":empty(k),"input_ols_r2":empty(r2),
                 "pos_range_counts":max(positions)-min(positions) if positions else "",
                 "state_counts":str(dict(states)),"phase_counts":str(dict(phases)),
                 "field_time_offsets":"未记录","error":""}
        audit.append(entry)
        if cat.startswith(("A_", "B_")) and len(timestamps) >= 3:
            lo, hi = min(timestamps), max(timestamps)
            step = 30 if hi-lo >= 90 else 10
            begin = lo
            while begin < hi:
                indices = [i for i,t in enumerate(timestamps) if begin <= t < begin+step]
                st = [timestamps[i] for i in indices]
                sv = [values[i] for i in indices]
                sk,sr = slope(st,sv)
                segments.append({"file":path.name,"category":cat,"start_s":begin,"end_s":min(begin+step,hi),
                                 "samples":len(sv),"ols_slope_mv_s":empty(sk),"ols_r2":empty(sr),
                                 "mean_mv":statistics.fmean(sv) if sv else "",
                                 "population_std_mv":statistics.pstdev(sv) if sv else ""})
                begin += step

for name, rows in (("数据审计.csv",audit),("漂移分段统计.csv",segments)):
    columns = list(dict.fromkeys(k for row in rows for k in row))
    with (OUTPUT / name).open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
print(f"审计 {len(audit)} 个 CSV，统一表保留 {sum(x.get('rows',0) for x in audit)} 行")
print("分类", dict(Counter(x["category"] for x in audit)))
