"""AGD200 静止工件闭环验证。起点应已停稳、悬空且轴已使能。"""

import argparse
import csv
import json
import math
import statistics
import time
from datetime import datetime
from pathlib import Path

from agd_link import Link
import probe_record as rec

REASONS = {1: "过载", 2: "失去接触", 3: "到达下探目标但未接触",
           4: "下探位置边界", 5: "停止命令"}
FIELDS = (*rec.FIELDS, "inband_count", "stop_reason", "phase")


def read(link, key):
    try:
        return rec.num(link.rd(key))
    except ValueError as exc:
        raise RuntimeError(f"{key} 读取失败 {exc}") from exc


def command(link, text):
    reply = link.wr(text).strip()
    if "ERR" in reply.upper():
        raise RuntimeError(f"{text} 执行失败 {reply}")


def write_checked(link, key, value):
    command(link, f"{key}={value}")
    observed = read(link, key)
    if observed != value:
        raise RuntimeError(f"{key} 期望 {value}，回读 {observed}")
    return observed


def wait_for(check, message, seconds=2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise RuntimeError(message)


def configure(link, args, record):
    if read(link, "AMotionStat") != 0:
        raise RuntimeError("轴仍在运动，需先停稳")
    if read(link, "AMotorOn") != 1 or read(link, "AMotionMode") != 1:
        raise RuntimeError("试验需在轴已使能、位置模式 MotionMode=1 下开始")
    if read(link, "AConFlt") != 0:
        raise RuntimeError("控制器有故障")
    start = read(link, "APos")
    if args.lift is not None and start > args.lift + 30:
        raise RuntimeError(f"请先将测头抬至 {args.lift} counts 附近或更高处")
    if start + args.travel > args.down_limit:
        raise RuntimeError(f"下探目标 {start + args.travel} 超出边界 {args.down_limit}")
    if read(link, "AProgStat[1]") == 1:
        if read(link, "AGenData[8]") in (1, 2) or read(link, "AGenData[1]") != 0:
            raise RuntimeError("控制器已有闭环任务")
        command(link, "AProgHalt[1]")
        wait_for(lambda: read(link, "AProgStat[1]") == 0, "旧程序未退出")

    parameters = record["readback"]
    zero = round(statistics.median(read(link, "AAInPort[1]") for _ in range(9)))
    for index, value in {
        1: 0, 2: zero, 4: args.target, 5: args.band, 6: args.minstep,
        7: args.travel, 8: 0, 12: 10, 13: args.protect, 14: args.speed,
        20: args.maxdepth, 23: args.gain10, 24: args.maxstep,
        26: 60, 29: 80, 32: args.down_limit, 34: 0,
    }.items():
        key = f"AGenData[{index}]"
        parameters[key] = write_checked(link, key, value)

    before = read(link, "AGenData[10]")
    command(link, "AProgRun[1],1")
    wait_for(lambda: read(link, "AProgStat[1]") == 1 and
             read(link, "AGenData[10]") != before, "UPL 主循环未启动")
    if read(link, "AProgError[1]") != 0 or read(link, "AGenData[34]") != 5:
        raise RuntimeError("UPL 程序出错或接口版本不匹配，需使用 v5")
    parameters["AGenData[34]"] = 5
    record["start_pos_counts"] = start

    for key, value in {"APTPKeepMoving": 1, "AAccel": 200000, "ADecel": 200000,
                       "ASpeed": args.speed, "AAbsTrgt": start}.items():
        parameters[key] = write_checked(link, key, value)


def stop_and_verify(link, record):
    try:
        command(link, "AGenData[1]=2")
        wait_for(lambda: read(link, "AGenData[1]") == 0, "UPL 未确认停止命令", 0.5)
    except Exception as exc:
        record["upl_stop_issue"] = str(exc)
        try:
            command(link, "AProgHalt[1]")
        except Exception as halt_error:
            record["upl_halt_issue"] = str(halt_error)
    command(link, "AStop")
    wait_for(lambda: read(link, "AMotionStat") == 0, "AStop 后运动状态未清零")
    first = read(link, "APos")
    time.sleep(0.1)
    last = read(link, "APos")
    record["stop_pos_counts"] = [first, last]
    if abs(last - first) > 5 or read(link, "AMotionStat") != 0:
        raise RuntimeError("停止后位置仍在变化")
    if "upl_halt_issue" in record:
        raise RuntimeError("运动已停止，但 UPL 未确认退出")
    record["stop_confirmed"] = True


def return_to_start(link, args, rows, record, trial_start):
    target = record["start_pos_counts"]
    record["return_target_counts"] = target
    if read(link, "AMotorOn") != 1 or read(link, "AConFlt") != 0:
        raise RuntimeError("回程前控制器故障或电机未使能")
    if read(link, "AMotionMode") != 1 or read(link, "AMotionStat") != 0:
        raise RuntimeError("回程前位置模式或运动状态异常")
    position = read(link, "APos")
    if position < target - 5:
        raise RuntimeError("起点位于当前下方，无法按抬起方向回程")
    if abs(position - target) <= 5:
        record["return_pos_counts"] = position
        record["return_confirmed"] = True
        return

    # 完成后规划器应退出运动状态，避免保持持续跟踪。
    write_checked(link, "APTPKeepMoving", 0)
    write_checked(link, "ASpeed", args.speed)
    write_checked(link, "AAbsTrgt", target)
    record["return_started"] = True
    try:
        command(link, "ABegin")
        timeout = abs(position - target) / args.speed * 2 + 10
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if read(link, "AMotorOn") != 1 or read(link, "AConFlt") != 0:
                raise RuntimeError("回程时控制器故障或电机失能")
            row = rec.read_all(link)
            row["t_s"] = round(time.monotonic() - trial_start, 3)
            row["inband_count"] = read(link, "AGenData[27]")
            row["stop_reason"] = read(link, "AGenData[33]")
            row["phase"] = "return"
            rows.append(row)
            if row["pos"] > args.down_limit or row["posref"] > args.down_limit:
                raise RuntimeError("回程时检测到向下位置越界")
            motion = read(link, "AMotionStat")
            if motion == 0 and abs(row["pos"] - target) <= 5:
                time.sleep(0.1)
                final_pos = read(link, "APos")
                if read(link, "AMotionStat") == 0 and abs(final_pos - target) <= 5:
                    record["return_pos_counts"] = final_pos
                    record["return_confirmed"] = True
                    return
            time.sleep(args.interval)
        raise RuntimeError("回程超时或未确认到达起点")
    except BaseException:
        try:
            command(link, "AStop")
            wait_for(lambda: read(link, "AMotionStat") == 0, "回程异常后未确认停止")
        except Exception as stop_error:
            record["return_stop_error"] = str(stop_error)
        raise


def run_trial(link, args, rows, record):
    configure(link, args, record)
    trial_start = time.monotonic()
    try:
        command(link, "ABegin")
        wait_for(lambda: read(link, "AMotionStat") & 1, "PTP 规划器未进入运行")
        command(link, "AGenData[1]=1")
        start = time.monotonic()
        hold_start = None
        while True:
            now = time.monotonic()
            elapsed = now - start
            row = rec.read_all(link)
            row["t_s"] = round(elapsed, 3)
            row["inband_count"] = read(link, "AGenData[27]")
            row["stop_reason"] = read(link, "AGenData[33]")
            row["phase"] = "trial"
            rows.append(row)
            state = row["state"]
            if row["err"]:
                return f"UPL ERR {row['err']}"
            if state == 3:
                return REASONS.get(row["stop_reason"], "原因未知的控制器保护")
            if row["pos"] > args.down_limit or row["posref"] > args.down_limit:
                return "下探位置越界"
            if row["drop_mv"] > args.protect - 20:
                return "上位机过载预保护"
            if state == 2:
                if hold_start is None:
                    hold_start = now
                if now - hold_start >= args.hold:
                    return "保持完成"
            else:
                hold_start = None
                if state == 0 and elapsed > 1:
                    return "UPL 未进入闭环或任务已中断"
            if elapsed >= args.timeout:
                return "实验超时"
            time.sleep(args.interval)
    finally:
        try:
            stop_and_verify(link, record)
        except Exception as exc:
            record["stop_error"] = str(exc)
        if record["stop_confirmed"]:
            try:
                return_to_start(link, args, rows, record, trial_start)
            except BaseException as exc:
                record["return_error"] = str(exc) or type(exc).__name__
                if isinstance(exc, KeyboardInterrupt):
                    raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="控制器内恒力闭环")
    parser.add_argument("--down-limit", type=int, required=True,
                        help="现场确认的向下绝对位置边界 counts，必须为负数")
    for key, default in {
        "target": 50, "band": 6, "travel": 19500, "speed": 200, "gain10": 36,
        "minstep": 2, "maxstep": 8, "maxdepth": 200, "protect": 300,
    }.items():
        parser.add_argument(f"--{key}", type=int, default=default)
    parser.add_argument("--lift", type=int, help="允许开始的最下方抬升位置")
    parser.add_argument("--hold", type=float, default=30)
    parser.add_argument("--interval", type=float, default=0.05)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args(argv)
    if (args.down_limit >= 0 or not 0 < args.minstep <= args.maxstep
            or not 10 < args.target - args.band < args.target + args.band < args.protect - 20
            or min(args.travel, args.speed, args.gain10, args.maxdepth) <= 0
            or any(not math.isfinite(x) or x <= 0 for x in (args.hold, args.interval, args.timeout))
            or args.hold >= args.timeout):
        parser.error("控制参数或试验时间超出有效范围")

    if Path(args.name).name != args.name or not args.name.strip():
        parser.error("--name 必须是单独的文件名")

    folder = Path(rec.DATA_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / f"{args.name}_{datetime.now():%Y%m%d_%H%M%S_%f}"
    rows = []
    record = {"requested": vars(args), "readback": {}, "stop_confirmed": False,
              "return_started": False, "return_confirmed": False}
    try:
        with Link() as link:
            record["outcome"] = run_trial(link, args, rows, record)
    except KeyboardInterrupt:
        record["outcome"] = "人工中断"
    except Exception as exc:
        record["outcome"] = str(exc)

    if rows:
        with Path(f"{base}.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        hold = [row["drop_mv"] for row in rows if row["state"] == 2 and row["phase"] == "trial"]
        if hold:
            record["hold_statistics"] = {
                "samples": len(hold),
                "mean_mv": statistics.mean(hold),
                "population_std_mv": statistics.pstdev(hold),
                "in_band_fraction": sum(abs(x - args.target) <= args.band for x in hold) / len(hold),
            }
        try:
            rec.plot(rows, Path(f"{base}.png"), args.name, args.target, args.band)
        except Exception as exc:
            record["plot_error"] = str(exc)
    record["passed"] = (record["outcome"] == "保持完成" and
                        record["stop_confirmed"] and record["return_confirmed"])
    Path(f"{base}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{record['outcome']} · 停稳确认 {record['stop_confirmed']} · "
          f"回起点确认 {record['return_confirmed']} · {base}.json")
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
