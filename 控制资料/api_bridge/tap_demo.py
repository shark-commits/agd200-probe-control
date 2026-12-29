"""离线演示触发即撤。只使用虚拟轴和虚拟时钟，无设备入口。"""
import argparse
import math
from pathlib import Path
from datetime import datetime

from probe_tap import TapConfig, run_taps
from tap_sim import TapSim


PROJECT = Path(__file__).resolve().parents[2]
SOURCE = PROJECT / "07_控制器程序" / "probe_tap.pup2"
# 纯合成的坐标、信号和时序，不能作为设备参数。
DEMO = TapConfig(upper=-500, start=-300, down_limit=-100, travel=140,
                 guard_margin=30, accel=100000, decel=100000,
                 min_clearance=20, speed=200, clear_zero_mv=-50, release_mv=6,
                 threshold_mv=12, protect_mv=90, phase_loops=500, timeout_s=3,
                 count=5)


class VirtualBench:
    """每 5 ms 执行一轮源码。位置反馈滞后一个采样，X 匀速经过起伏表面。"""

    data_source = "synthetic"

    def __init__(self):
        self.sim = TapSim(SOURCE)
        self.ticks = 0
        self.axis = self.sim.axis
        self.axis.update(AMotorOn=1, AConFlt=0, AMotionStat=0, AOperationMode=3,
                         AMotionMode=1, ARelTrgt=0, APTPKeepMoving=0,
                         AAccel=100000, ADecel=100000, ARevPLim=-1000, AFwdPLim=0,
                         APos=DEMO.start, APosRef=DEMO.start, AVelRef=0, APosErr=0,
                         AAbsTrgt=DEMO.start, ASpeed=DEMO.speed)
        self.axis.update({"AProgStat[1]": 1, "AProgError[1]": 0,
                          "AAInPort[1]": DEMO.clear_zero_mv})
        self.commands = []
        self.targets = []
        self.events = []

    def monotonic(self):
        return self.ticks / 200

    def sleep(self, seconds):
        for _ in range(round(seconds * 200)):
            self.step()

    def voltage(self):
        surface = -220 + round(12 * math.sin(self.monotonic() * 1.5))
        return DEMO.clear_zero_mv - 4 * max(0, self.axis["APos"] - surface)

    def step(self):
        a, g = self.axis, self.sim.g
        self.ticks += 1
        old = a["APosRef"]
        delta = 0
        if a["AMotionStat"]:
            delta = max(-1, min(1, a["AAbsTrgt"] - old))
        a["APos"] = old
        a["APosRef"] += delta
        a["APosErr"] = delta
        a["AVelRef"] = delta * 200
        a["AAInPort[1]"] = self.voltage()
        previous = g[102]
        self.sim.tick()
        self.targets.extend(self.sim.writes)
        if previous == 1 and g[102] == 2:
            self.events.append((g[130], g[134], self.monotonic()))

    def rd(self, key):
        if key.startswith("AGenData["):
            return str(self.sim.g[int(key[9:-1])])
        if key == "APos" and self.axis["AMotionStat"]:
            raise AssertionError("不允许在虚拟运动中异步读取 APos")
        return str(self.axis[key])

    def wr(self, command):
        self.commands.append(command)
        if command == "ABegin":
            self.axis["AMotionStat"] = 1
        elif command == "AStop":
            self.axis["AMotionStat"] = 0
        else:
            key, value = command.split("=")
            if key.startswith("AGenData["):
                self.sim.g[int(key[9:-1])] = int(value)
            elif key in ("AAbsTrgt", "ASpeed", "APTPKeepMoving"):
                self.axis[key] = int(value)
            else:
                raise AssertionError(command)
        return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="新的模拟结果 CSV 路径")
    args = parser.parse_args()
    path = args.output or (PROJECT / "output" / "弹跳测量" /
                           f"纯模拟_TapV1_{datetime.now():%Y%m%d_%H%M%S_%f}.csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    bench = VirtualBench()
    run_taps(bench, DEMO, path, clock=bench)
    print("纯模拟，未连接控制器。位置单位 counts，时间为虚拟时钟。")
    for i, (first, confirmed, t) in enumerate(bench.events, 1):
        print(f"{i}  首次越阈 {first}  确认 {confirmed}  回撤指令 {t:.3f} s")
    print(f"共 {len(bench.events)} 点，虚拟终点 {bench.axis['APos']}，文件 {path}")


if __name__ == "__main__":
    main()
