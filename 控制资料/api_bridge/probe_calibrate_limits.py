"""低速验证可用行程，遇持续停滞立即停止，回读并写入内缩后的软限位。"""
import argparse
from collections import deque
import csv
import json
from pathlib import Path
import time

from probe_contact_hold import connect


def move_to(device, target, speed, writer, origin, phase):
    before = device.sample()
    if before.motion or before.fault or before.enabled != 1:
        raise RuntimeError(f"{phase} 初始状态不满足运动条件：{before}")
    lower, upper = device.read("ARevPLim"), device.read("AFwdPLim")
    if not lower <= target <= upper:
        raise RuntimeError("校准目标超出当前保护边界")
    active = True
    try:
        for command in ("AMotionMode=1", f"ASpeed={speed}", f"AAbsTrgt={target}"):
            device.cmd(command)
        if device.read("AAbsTrgt") != target:
            raise RuntimeError("位置目标回读不一致")
        device.cmd("ABegin")
        begin = time.monotonic()
        deadline = begin + abs(target - before.pos) / speed * 1.5 + 5
        history = deque()
        last_print = 0
        while time.monotonic() < deadline:
            now = time.monotonic()
            state = device.sample()
            writer.writerow((round(now - origin, 6), phase, state.pos, state.motion,
                             state.enabled, state.fault, state.voltage))
            if state.fault or state.enabled != 1:
                raise RuntimeError(f"{phase} 驱动器保护：{state}")
            if not lower <= state.pos <= upper:
                raise RuntimeError("位置超出原保护边界")
            if state.motion == 0 and abs(state.pos - target) <= 3:
                active = False
                return state.pos, "target_reached"
            history.append((now, state.pos))
            while history and now - history[0][0] > .25:
                history.popleft()
            if now - begin >= .8 and len(history) >= 4 and now - history[0][0] >= .20:
                positions = [pos for _, pos in history]
                if max(positions) - min(positions) <= 8 and abs(state.pos - target) > 30:
                    device.cmd("AStop")
                    stop_deadline = time.monotonic() + 1
                    while time.monotonic() < stop_deadline:
                        stopped = device.sample()
                        if stopped.motion == 0:
                            active = False
                            return stopped.pos, "stationary_before_target"
                        time.sleep(.01)
                    raise RuntimeError("停滞后停止未确认")
            if now - last_print > 10:
                print(f"{phase}：位置 {state.pos}，目标 {target}，故障 {state.fault}", flush=True)
                last_print = now
            time.sleep(.02)
        raise RuntimeError(f"{phase} 超时")
    finally:
        if active:
            device.cmd("AStop")
            if device.read("AMotionStat") != 0:
                time.sleep(.2)
                if device.read("AMotionStat") != 0:
                    raise RuntimeError("停止未确认")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--ip", default="172.1.1.101")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = {}
    with connect(args.ip) as device:
        low, high = device.read("ARevPLim"), device.read("AFwdPLim")
        state = device.sample()
        result["before"] = {"position": state.pos, "low": low, "high": high,
                            "enabled": state.enabled, "fault": state.fault}
        print(json.dumps(result["before"]), flush=True)
        if not args.execute:
            return
        if state.fault or state.motion:
            raise RuntimeError("轴需要静止且无故障")
        if not low <= state.pos <= high or device.read("AMaxVel") < 1000:
            raise RuntimeError("当前位置或标定速度不满足当前保护参数")
        # 只验证现有边界以内的行程，不放宽当前控制器保护。
        upper_target = min(0, high)
        lower_target = low + 500
        if lower_target >= state.pos or upper_target < state.pos:
            raise RuntimeError("当前位置不在本次双向验证范围")
        origin = time.monotonic()
        with args.out.open("x", encoding="utf8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("t_s", "phase", "position_counts", "motion", "enabled", "fault", "input_mv"))
            try:
                if state.enabled != 1:
                    device.servo_on()
                negative_end, negative_method = move_to(device, lower_target, 1000, writer, origin, "negative_sweep")
                print("负向停止位置", negative_end, negative_method, flush=True)
                # 反向后先确认已离开停止区，再走正向。
                relief = negative_end + 1000
                move_to(device, relief, 300, writer, origin, "negative_relief")
                positive_end, positive_method = move_to(device, upper_target, 500, writer, origin, "positive_sweep")
                reverse = negative_end + 500
                forward = positive_end - 500
                if reverse >= forward:
                    raise RuntimeError("两端之间可用行程不足")
                # 先离开正向停止区，再在静止状态写入缩进后的限位。
                move_to(device, forward - 500, 300, writer, origin, "positive_relief")
                for command in (f"ARevPLim={reverse}", f"AFwdPLim={forward}"):
                    device.cmd(command)
                if device.read("ARevPLim") != reverse or device.read("AFwdPLim") != forward:
                    raise RuntimeError("新软限位回读失败")
                result.update({
                    "negative_endpoint": negative_end, "negative_method": negative_method,
                    "positive_endpoint": positive_end, "positive_method": positive_method,
                    "reverse_soft_limit": reverse, "forward_soft_limit": forward,
                    "midpoint": (reverse + forward) // 2,
                })
                move_to(device, result["midpoint"], 1000, writer, origin, "midpoint")
                result["final_position"] = device.read("APos")
                result["fault"] = device.read("AConFlt")
                result["success"] = True
            except BaseException as exc:
                result["error"] = repr(exc)
                result["success"] = False
                raise
            finally:
                args.out.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
                print(json.dumps(result, ensure_ascii=False), flush=True)
                print("FILE", args.out, flush=True)


if __name__ == "__main__":
    main()
