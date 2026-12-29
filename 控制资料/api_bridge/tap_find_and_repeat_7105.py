"""7105 现场流程：固定高空起点找面 → 实测接触点上方小行程连续触测。

工件每次摆放位置不同，不沿用历史接触点。只由主机逐点更换 GD110/111，
仅适用于支持 GD210/211/212 的 7105。找面由主机采样，不替代驱动保护。
"""
import argparse
import csv
import datetime
import json
import statistics
import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

from probe_tap import TapConfig
from probe_tap_7105 import REVISION, run_taps
from tap_fault_scope import read, STAT

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "AGD200采集数据"


def cfg_at(start, travel, zero, args, count=1):
    c = TapConfig(upper=args.upper, start=start, down_limit=-1000, travel=travel,
                  min_clearance=20, guard_margin=500, speed=args.speed,
                  accel=100000, decel=100000, clear_zero_mv=zero,
                  release_mv=args.release, threshold_mv=args.threshold,
                  protect_mv=args.protect, phase_loops=20000,
                  timeout_s=120, count=count)
    c.validate(speed_max=2000)
    return c


def ack_or_abort(link):
    s = read(link, "AGenData[102]")
    if s == 3:
        checked_write(link, "AGenData[101]=13")
        time.sleep(.05)
    if read(link, "AGenData[102]") != 0:
        raise RuntimeError("任务非空闲，保留故障现场并中止")


def seek_start(link, target, speed):
    p = read(link, "APos")
    if abs(p - target) > 5:
        if (read(link, "AGenData[102]") != 0 or read(link, "AMotionStat") != 0
                or read(link, "AConFlt") or read(link, "AMotorOn") != 1):
            raise RuntimeError("换位前任务或轴非空闲")
        for cmd in ("AMotionMode=1", "ARelTrgt=0", "APTPKeepMoving=0",
                    "AAccel=100000", "ADecel=100000", f"ASpeed={speed}",
                    f"AAbsTrgt={target}"):
            checked_write(link, cmd)
        try:
            checked_write(link, "ABegin")
            until = time.monotonic() + 180
            while time.monotonic() < until:
                if read(link, "AConFlt") or read(link, "AMotorOn") != 1:
                    raise RuntimeError("换位时驱动异常")
                p = read(link, "APos")
                if abs(p - target) <= 5 and read(link, "AMotionStat") == 0:
                    return
                time.sleep(.02)
            raise TimeoutError(f"移到 {target} 超时")
        except BaseException:
            checked_write(link, "AStop")
            raise


def checked_write(link, cmd):
    reply = link.wr(cmd)
    if not isinstance(reply, str) or "ERR" in reply.upper():
        raise RuntimeError(f"{cmd} 应答异常 {reply!r}")


def write_rows(path, rows):
    if rows:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def append_point(path, point, output):
    # Each child run has count=1. Only the caller knows the batch index.
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            row.pop("point", None)
            output.append({"point": point, **row})


def find_surface(link, origin, zero, trace_file, args):
    """只接受无故障、压降未越保护线且已确认停止的触发。"""
    cfg_at(origin, args.find_travel, zero, args)
    target = origin + args.find_travel
    if (read(link, "AGenData[102]") != 0 or read(link, "AMotionStat") != 0
            or read(link, "AConFlt") or read(link, "AMotorOn") != 1
            or abs(read(link, "APos") - origin) > 5):
        raise RuntimeError("找面前任务、驱动或起点异常")
    for cmd in ("AMotionMode=1", "ARelTrgt=0", "APTPKeepMoving=0",
                "AAccel=100000", "ADecel=100000", f"ASpeed={args.speed}",
                f"AAbsTrgt={target}"):
        checked_write(link, cmd)
        key, value = cmd.split("=")
        if read(link, key) != int(value):
            raise RuntimeError(f"找面参数回读失败 {key}")
    t0 = time.monotonic()
    rows = []
    hit = None
    stopped = False
    try:
        try:
            checked_write(link, "ABegin")
            while time.monotonic() - t0 < 180:
                drop = zero - read(link, "AAInPort[1]")
                row = dict(t_s=round(time.monotonic() - t0, 4), pos=None, z_est=None,
                           drop_mv=drop, ref=None, motion=None, fault=None, phase="find")
                rows.append(row)
                if abs(drop) >= args.protect:
                    raise RuntimeError(f"找面压降达保护阈值 {drop} mV")
                row["fault"] = read(link, "AConFlt")
                if row["fault"]:
                    raise RuntimeError(f"找面过程驱动故障 {row['fault']}")
                row["pos"] = read(link, "APos")
                row["ref"] = read(link, "APosRef")
                row["z_est"] = row["ref"] - read(link, "APosErr")
                row["motion"] = read(link, "AMotionStat")
                if drop >= args.threshold:
                    hit = dict(pos=row["pos"], z_est=row["z_est"], drop_mv=drop)
                    break
                if row["motion"] == 0:
                    raise RuntimeError("找面运动结束，未越阈")
                time.sleep(.01)
            else:
                raise TimeoutError("找面超时未接触")
        finally:
            # Even a failed ABegin response may mean the axis started.
            checked_write(link, "AStop")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = read(link, "AMotionStat")
                drop = zero - read(link, "AAInPort[1]")
                fault = read(link, "AConFlt")
                rows.append(dict(t_s=round(time.monotonic()-t0, 4), pos=None, z_est=None,
                                 drop_mv=drop, ref=None, motion=state, fault=fault, phase="stop"))
                if state == 0:
                    stopped = True
                    break
                time.sleep(.01)
            if not stopped:
                raise TimeoutError("找面 AStop 后未确认停止")
        for row in rows:
            if abs(row["drop_mv"]) >= args.protect:
                raise RuntimeError(f"找面停止期间压降越界 {row['drop_mv']} mV")
            if row["fault"]:
                raise RuntimeError(f"找面停止期间驱动故障 {row['fault']}")
        if read(link, "AMotorOn") != 1:
            raise RuntimeError("找面停止后驱动失能")
        return hit, rows
    finally:
        write_rows(trace_file, rows)


def main():
    from agd_link import Link
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", default="Tap7105_找面连续触测")
    ap.add_argument("--first-start", type=int, default=-20000)
    ap.add_argument("--upper", type=int, default=-25000)
    ap.add_argument("--find-travel", type=int, default=10000)
    ap.add_argument("--lift", type=int, default=250)
    ap.add_argument("--travel", type=int, default=600)
    ap.add_argument("--speed", type=int, default=200)
    ap.add_argument("--threshold", type=int, default=50)
    ap.add_argument("--protect", type=int, default=300)
    ap.add_argument("--release", type=int, default=30)
    ap.add_argument("--count", type=int, default=10)
    args = ap.parse_args()

    cfg_at(args.first_start, args.find_travel, 0, args)
    if not (20 <= args.lift < args.travel <= 10000 and 1 <= args.count <= 1000):
        raise ValueError("抬升、行程或点数不合法")
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    base = DATA / f"{args.name}_{stamp}"
    ev_path, tr_path = base.with_suffix(".csv"), base.with_name(base.name + "_trace.csv")
    png_path, js_path = base.with_suffix(".png"), base.with_suffix(".json")
    all_events, all_frames, points = [], [], []
    error = None

    with Link() as link:
        link.data_source = "AGD200实机"
        if (read(link, "AGenData[100]") != REVISION or read(link, "AProgStat[1]") != 1
                or read(link, "AMotorOn") != 1 or read(link, "AConFlt") != 0
                or read(link, STAT) != 2 or read(link, "AGenData[102]") != 0
                or read(link, "AMotionStat") != 0):
            raise RuntimeError("找面前版本、驱动、任务或录波状态异常")
        checked_write(link, f"AGenData[210]=4")
        checked_write(link, f"AGenData[211]={args.speed}")
        checked_write(link, f"AGenData[212]=6")
        if [read(link, f"AGenData[{i}]") for i in (210, 211, 212)] != [4, args.speed, 6]:
            raise RuntimeError("运行门限回读不符")
        ack_or_abort(link)

        seek_start(link, args.first_start, args.speed)
        zero0 = int(statistics.median([read(link, "AAInPort[1]") for _ in range(9)]))
        tp_find = base.with_name(f"{base.name}_find_trace.csv")
        try:
            hit, find_rows = find_surface(link, args.first_start, zero0, tp_find, args)
        except BaseException as exc:
            js_path.write_text(json.dumps(dict(status="aborted", stage="find", error=str(exc),
                config=vars(args), find_trace=str(tp_find), points=[]), ensure_ascii=False,
                indent=2), encoding="utf-8")
            raise
        first_z = hit["z_est"]
        find_row = dict(status="ok", start_pos=str(args.first_start), zero_mv=str(zero0),
                        first_z_est=str(first_z), first_drop_mv=str(hit["drop_mv"]),
                        find_frames=len(find_rows), source=str(tp_find))
        ack_or_abort(link)
        start = first_z - args.lift
        cfg_at(start, args.travel, zero0, args)
        # 不回初始高度，接触后就近只抬 lift counts
        seek_start(link, start, args.speed)
        print(f"找面完成 first_z={first_z} drop={hit['drop_mv']} 下点起点={start}（不回原点）", flush=True)

        batch_start = time.monotonic()
        for i in range(1, args.count + 1):
            seek_start(link, start, args.speed)
            zero = int(statistics.median([read(link, "AAInPort[1]") for _ in range(9)]))
            ep = base.with_name(f"{base.name}_p{i}.csv")
            tp = base.with_name(f"{base.name}_p{i}_trace.csv")
            row_err = None
            offset = time.monotonic() - batch_start
            try:
                run_taps(link, cfg_at(start, args.travel, zero, args), ep, trace_path=tp)
            except Exception as exc:
                row_err = str(exc) or type(exc).__name__
                error = f"点 {i}: {row_err}"
            if ep.exists():
                append_point(ep, i, all_events)
                write_rows(ev_path, all_events)
                ep.unlink()
            if tp.exists():
                first_frame = len(all_frames)
                append_point(tp, i, all_frames)
                for frame in all_frames[first_frame:]:
                    frame["batch_s_est"] = offset + float(frame["t_s"])
                write_rows(tr_path, all_frames)
                tp.unlink()
            if not row_err and (not all_events or all_events[-1]["point"] != i
                                or all_events[-1]["status"] != "ok"):
                row_err = error = f"点 {i} 缺少有效事件"
            if row_err:
                print("失败", error, flush=True)
                break
            ok_row = all_events[-1]
            points.append(dict(point=i, start=start, zero=zero, first_z=int(ok_row["first_z_est"]),
                               peak=int(ok_row["peak_drop_mv"]), elapsed=float(ok_row["finished_s"])))
            print(f"点 {i}/{args.count}: first_z={ok_row['first_z_est']} peak={ok_row['peak_drop_mv']}", flush=True)
            ack_or_abort(link)
        final = {k: read(link, k) for k in ["AMotorOn", "AConFlt", "APos", "AGenData[102]", "AGenData[107]", STAT]}

    zs = [p["first_z"] for p in points]
    stats = dict(find_first_z=first_z, ok=len(points), attempted=len(points) + (1 if error else 0),
                 first_z_range=max(zs) - min(zs) if zs else None,
                 first_z_std=statistics.stdev(zs) if len(zs) > 1 else None,
                 peak_max=max(p["peak"] for p in points) if points else None,
                 cycle_mean=round(statistics.mean(p["elapsed"] for p in points), 3) if points else None)
    js_path.write_text(json.dumps(dict(status="ok" if not error else "aborted", error=error,
                                       config=vars(args), stats=stats, first_event=find_row,
                                       points=points, final=final,
                                       event_csv=str(ev_path), trace_csv=str(tr_path),
                                       png=str(png_path)), ensure_ascii=False, indent=2), encoding="utf-8")
    if all_frames:
        t = [r["batch_s_est"] for r in all_frames]
        fig, ax = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
        ax[0].plot(t, [int(r["pos"]) for r in all_frames], ".", ms=1, color="#2b7bbb")
        ax[0].set_ylabel("位置 counts"); ax[0].grid(alpha=.3)
        ax[1].plot(t, [int(r["drop_mv"]) for r in all_frames], ".", ms=1, color="#1b9e77")
        ax[1].axhline(args.threshold, color="#d95f02", ls="--", lw=1)
        ax[1].set_ylabel("压降 mV"); ax[1].set_xlabel("批次相对时间估计 (s)"); ax[1].grid(alpha=.3)
        fig.suptitle(f"Tap7105 找面+连续触测 | ok {len(points)}/{args.count} | "
                     + (f"极差 {stats['first_z_range']} counts, 周期 {stats['cycle_mean']} s" if points else error or ""))
        fig.tight_layout(); fig.savefig(png_path, dpi=130); plt.close(fig)
    print("STATS", json.dumps(stats, ensure_ascii=False), flush=True)
    print("FILES", ev_path, tr_path, png_path, js_path, flush=True)


if __name__ == "__main__":
    main()
