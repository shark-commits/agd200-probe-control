"""Tap 7105 fixed-start batch. Running this file only exercises a synthetic bench."""
import csv
import json
import statistics
import time
from datetime import datetime
from dataclasses import asdict
from pathlib import Path

from probe_tap_7105 import run_taps, REVISION

ROOT = Path(__file__).resolve().parents[2]


def summarize(path, config):
    with path.open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    ok = [r for r in rows if r["status"] == "ok" and r["stop_confirmed"] == "True"]
    z = [int(r["first_z_est"]) for r in ok]
    fire = [float(r["fire_s"]) for r in ok]
    intervals = [b - a for a,b in zip(fire,fire[1:])]
    return dict(attempted=len(rows), valid=len(ok), planned=config.count,
                completed=len(rows)==len(ok)==config.count,
                invalid=[dict(point=r["point"], detail=r["detail"], cleanup=r["cleanup"],
                              fault=r["fault"], subcode=r["fault_detail"],
                              stop_confirmed=r["stop_confirmed"]) for r in rows if r not in ok],
                first_z_range_counts=max(z)-min(z) if z else None,
                first_z_sample_std_counts=statistics.stdev(z) if len(z)>1 else None,
                peak_drop_mv=max((int(r["peak_drop_mv"]) for r in ok),default=None),
                max_return_error_counts=max((abs(int(r["return_pos"])-config.start) for r in ok),
                                            default=None),
                host_fire_intervals_s=intervals,
                host_fire_interval_mean_s=statistics.mean(intervals) if intervals else None,
                group_elapsed_s=float(rows[-1]["finished_s"]) if rows else None)


def record_group(link, config, *, clock=time, directory=None):
    """Caller owns session and confirms physical clearance. No seek, reset, enable or retry."""
    config.validate(speed_max=2000)
    synthetic = getattr(link, "data_source", None) == "synthetic"
    if directory is None:
        directory = ROOT / ("output/弹跳测量/Tap7105" if synthetic else "AGD200采集数据")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder = Path(directory) / (("synthetic" if synthetic else "Tap") + "7105_" + stamp)
    folder.mkdir(parents=True,exist_ok=False)
    events, trace = folder/"events.csv", folder/"trace.csv"
    meta = dict(revision=REVISION, synthetic=synthetic, config=asdict(config),
                start_local=stamp, status="incomplete")
    def save():
        temp = folder / "summary.json.tmp"
        temp.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
        temp.replace(folder / "summary.json")
    save()
    try:
        run_taps(link,config,events,clock=clock,trace_path=trace)
        meta.update(summarize(events,config))
        meta["status"] = "complete" if meta["completed"] else "incomplete"
        save()
    except BaseException as exc:
        meta.update(status="aborted",error=str(exc))
        try:
            if events.exists():
                meta.update(summarize(events,config))
            save()
        except Exception as logging_error:
            exc.add_note(f"汇总保存失败 {logging_error}")
        exc.add_note(f"本组记录 {folder}")
        raise
    return folder


if __name__ == "__main__":
    from dataclasses import replace
    from tap_demo import VirtualBench, DEMO, SOURCE
    from tap_sim import TapSim
    for case in ("fixed", "jitter", "transient_spread"):
        b = VirtualBench()
        b.sim = TapSim(SOURCE.with_name("probe_tap_7105.pup2"))
        b.sim.axis = b.axis
        b.data_source = "synthetic"
        b.voltage = lambda: (-50 - 4 * max(0,b.axis["APos"]+220)
                             + (0 if case=="fixed" else (b.ticks % 5) - 2))
        original = b.step
        def step():
            g = b.sim.g
            if case != "fixed" and g[102]==5 and b.axis["AMotionStat"]:
                b.ticks += 1
                offset = (-2, 0, 2, 0)[b.ticks % 4]
                if case=="transient_spread" and 3 <= g[109] <= 8:
                    offset = 3 if g[109] % 2 else -3
                b.axis["APosErr"] = -offset
                b.axis["AMotionStat"] = 33
                b.sim.tick()
                b.targets.extend(b.sim.writes)
            else:
                original()
        b.step = step
        folder = record_group(b,replace(DEMO,count=10),clock=b)
        (folder / "scenario.txt").write_text(case,encoding="utf-8")
        print("纯模拟",case,folder)
