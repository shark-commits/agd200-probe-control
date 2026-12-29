"""Tap V1 主机接口。调用方提供独占 Link 和已核实的参数，不下载、启动程序或使能电机。

实际运动入口为 run_taps()。本文件无自动运行入口。离线演示见 tap_demo.py。
"""
import csv
import math
import statistics
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path


REVISION = 7103
# Mirror GD[148]. A stop request (9 or 41) also has bit 0 set.
PTP_ACTIVE = (1, 17, 33, 65)
FAULTS = {1: "压降越界", 2: "到行程末未确认接触", 3: "位置越界",
          4: "参数或序号错误", 5: "主机中止", 6: "心跳超时", 7: "阶段超时",
          8: "驱动或规划器异常", 9: "悬空或触发距离不符", 10: "命令顺序错误"}
EVENT = {130: "first_z_est", 131: "first_drop_mv", 132: "first_loop",
         133: "first_posref", 134: "confirm_z_est", 135: "confirm_drop_mv",
         136: "confirm_loop", 137: "confirm_posref", 138: "peak_drop_mv"}
COLUMNS = ("seq", "status", "fault", "detail", "cleanup", "stop_confirmed",
           "start_pos", "zero_mv", "fire_s", "observed_s", "first_after_s",
           "first_before_s", "confirm_after_s", "confirm_before_s", *EVENT.values(),
           "return_pos", "finished_s", "source")


@dataclass(frozen=True)
class TapConfig:
    upper: int
    start: int
    down_limit: int
    travel: int
    min_clearance: int
    guard_margin: int
    speed: int
    accel: int
    decel: int
    clear_zero_mv: int
    release_mv: int
    threshold_mv: int
    protect_mv: int
    phase_loops: int
    timeout_s: float
    count: int = 1

    def validate(self, *, speed_max=200):
        if any(type(getattr(self, f.name)) is not int for f in fields(self)
               if f.name != "timeout_s"):
            raise ValueError("位置、速度、压降、循环和次数必须为整数")
        if not (10 <= self.guard_margin <= 10000
                and -112500 <= self.upper < self.start - self.guard_margin
                and 5 < self.min_clearance < self.travel <= 10000
                and self.start + self.travel + self.guard_margin < self.down_limit < 0):
            raise ValueError("起点、上下边界、下探距离或最小抬升间隙不合法")
        if not (0 < self.speed <= speed_max and 100 <= self.accel <= 2_000_000_000
                and 100 <= self.decel <= 2_000_000_000 and abs(self.clear_zero_mv) <= 9999
                and 0 < self.release_mv < self.threshold_mv < self.protect_mv <= 300):
            raise ValueError("速度、悬空参考、释放、接触或保护阈值不合法")
        if not (12 <= self.phase_loops <= 60000 and 1 <= self.count <= 1000
                and type(self.timeout_s) in (float, int)
                and math.isfinite(self.timeout_s) and 0 < self.timeout_s <= 600):
            raise ValueError("循环上限、超时时间或次数不合法")


def _key(index):
    return f"AGenData[{index}]" if isinstance(index, int) else index


class _Trial:
    """一组有限次测量。每一弹需重新通过静止预检、ARM 与 FIRE。"""

    revision = REVISION
    extra_columns = ()

    def window_ready(self):
        return self.read(168) == 8

    def __init__(self, link, config, clock):
        self.link, self.cfg, self.clock = link, config, clock
        self.t0 = clock.monotonic()
        self.beat = 0

    def read(self, key):
        raw = self.link.rd(_key(key))
        try:
            value = float(raw)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"{_key(key)} 应答异常 {raw!r}") from exc
        if not value.is_integer() or not -2**31 <= value < 2**31:
            raise RuntimeError(f"{_key(key)} 应答无效 {raw!r}")
        return int(value)

    def expect(self, key, wanted):
        actual = self.read(key)
        if actual != wanted:
            raise RuntimeError(f"{_key(key)} 应为 {wanted}，实际 {actual}")

    def send(self, command):
        # Empty replies are not proof of success. Check state or read back below.
        reply = self.link.wr(command)
        if not isinstance(reply, str) or "ERR" in reply.upper():
            raise RuntimeError(f"{command} 应答异常 {reply!r}")

    def set(self, key, value):
        self.send(f"{_key(key)}={value}")
        self.expect(key, value)

    def check_drive(self):
        self.expect("AMotorOn", 1)
        self.expect("AConFlt", 0)

    def check_task(self):
        self.expect("AProgStat[1]", 1)
        self.expect("AProgError[1]", 0)
        self.expect(100, self.revision)

    def heartbeat(self):
        self.beat += 1
        self.set(103, self.beat)

    def wait(self, predicate, limit, name):
        deadline = self.clock.monotonic() + limit
        while self.clock.monotonic() < deadline:
            if predicate():
                return
            self.clock.sleep(.01)
        raise TimeoutError(name)

    def clear_window(self, reference):
        """只在确认回到指定机械起点后取零，沿用整组初始悬空值限制累计偏移。"""
        c = self.cfg
        samples, positions = [], []
        for _ in range(9):
            self.expect("AMotionStat", 0)
            pos = self.read("APos")
            value = self.read("AAInPort[1]")
            if abs(pos - c.start) > 5 or abs(value - reference) > c.release_mv:
                raise RuntimeError("起点位置或压降未恢复，禁止重新调零")
            if abs(value - c.clear_zero_mv) > c.release_mv:
                raise RuntimeError("偏离本组悬空参考，禁止累计重置零点")
            positions.append(pos)
            # 同 stop()，与实机悬空微振上界对齐
            if max(positions) - min(positions) > 6:
                raise RuntimeError("悬空位置窗极差超过 6 counts")
            samples.append(value)
            self.clock.sleep(.01)
        return int(statistics.median(samples))

    def preflight(self, row, reference):
        c = self.cfg
        self.check_task()
        self.expect(102, 0)
        self.expect(101, 0)
        self.expect(107, 0)
        self.check_drive()
        self.expect("AMotionStat", 0)
        self.expect("AOperationMode", 3)
        self.expect("AMotionMode", 1)
        self.expect("ARelTrgt", 0)
        self.expect("APTPKeepMoving", 0)
        if not (self.read("ARevPLim") < c.upper and c.down_limit < self.read("AFwdPLim")):
            raise RuntimeError("试验边界必须在现有软件限位内")
        self.expect("AAccel", c.accel)
        self.expect("ADecel", c.decel)
        loops = self.read(104)
        row["start_pos"] = c.start
        row["zero_mv"] = self.clear_window(reference)
        if self.read(104) <= loops:
            raise RuntimeError("Tap 任务循环未更新")
        seq = self.read(108) + 1
        if not 1 <= seq <= 2_000_000_000:
            raise RuntimeError("测点序号无效")
        row["seq"] = seq
        self.check_task()
        self.expect(102, 0)
        self.check_drive()
        self.expect("AMotionStat", 0)
        if self.read("APosRef") != c.start:
            raise RuntimeError("规划参考与指定起点不一致，不能启动零距离 PTP")
        return {110: c.start, 111: c.travel, 112: c.down_limit, 113: row["zero_mv"],
                114: c.threshold_mv, 115: c.protect_mv, 116: c.release_mv, 117: c.speed,
                118: c.phase_loops, 119: seq, 141: c.min_clearance, 142: c.upper,
                163: c.guard_margin, 164: c.accel, 165: c.decel}

    def state(self, row):
        self.check_task()
        s = self.read(102)
        if s == 4:
            code = row["fault"] = self.read(107)
            raise RuntimeError(f"Tap 故障 {code} {FAULTS.get(code, '未知')}")
        self.check_drive()
        return s

    def stop(self, row):
        self.send("AStop")
        self.wait(lambda: self.read("AMotionStat") == 0, 2, "AStop 后仍未停稳")
        positions = []
        for i in range(11):
            if i:
                self.clock.sleep(.01)
            self.expect("AMotionStat", 0)
            positions.append(self.read("APos"))
        row["return_pos"] = positions[-1]
        # 实机悬空静止时编码器微振 0.1 s 内极差可达 6 counts（与 GD169/170 实测一致）；
        # 原 4 counts 判据会误判已完成的测点，故与 UPL 位置窗对齐放宽到 6。
        if max(positions) - min(positions) > 6:
            raise RuntimeError("停止后实际位置仍在变化")
        self.check_drive()
        row["stop_confirmed"] = True

    def capture(self, row):
        self.expect(108, row["seq"])
        self.expect(140, 1)
        row.update({name: self.read(k) for k, name in EVENT.items()})
        self.expect(108, row["seq"])
        self.expect(102, 3)
        self.expect(107, 0)
        c = self.cfg
        if not (row["confirm_loop"] - row["first_loop"] == 3
                and c.threshold_mv < min(row["first_drop_mv"], row["confirm_drop_mv"])
                and max(row["first_drop_mv"], row["confirm_drop_mv"])
                <= row["peak_drop_mv"] < c.protect_mv
                and row["first_z_est"] >= c.start + c.min_clearance
                and all(c.upper < row[k] < c.down_limit for k in
                        ("first_z_est", "confirm_z_est", "first_posref", "confirm_posref"))):
            raise RuntimeError("测点锁存值不一致")

    def one(self, row, reference):
        params = self.preflight(row, reference)
        c = self.cfg
        for key, value in params.items():
            self.set(key, value)
        self.heartbeat()
        self.expect("AMotionStat", 0)
        self.expect("ARelTrgt", 0)
        self.expect("AMotionMode", 1)
        self.expect("APosRef", c.start)
        self.set("ASpeed", c.speed)
        self.set("AAbsTrgt", c.start)
        armed = begun = False
        try:
            self.set("APTPKeepMoving", 1)
            armed = True
            self.send("AGenData[101]=11")
            self.wait(lambda: self.state(row) == 5, 1, "ARM 未确认")
            self.expect("AMotionStat", 0)
            self.expect("AAbsTrgt", c.start)
            self.expect("APosRef", c.start)
            self.expect("ARelTrgt", 0)
            begun = True
            self.send("ABegin")
            self.wait(lambda: self.read("AMotionStat") in PTP_ACTIVE, 1, "PTP 未就绪")
            self.heartbeat()
            def ready():
                if self.state(row) != 5:
                    raise RuntimeError("ARM 状态丢失")
                self.heartbeat()
                return self.window_ready() and self.read("AMotionStat") in PTP_ACTIVE

            self.wait(ready, 1, "零距离 PTP 位置窗未确认")
            self.expect(102, 5)
            self.expect(101, 0)
            anchors = []

            def anchor():
                before = self.clock.monotonic() - self.t0
                tick = self.read(104)
                if anchors and tick < anchors[-1][0]:
                    raise RuntimeError("UPL 循环号回退")
                anchors.append((tick, before, self.clock.monotonic() - self.t0))

            anchor()
            row["fire_s"] = self.clock.monotonic() - self.t0
            self.send("AGenData[101]=12")

            def done():
                state = self.state(row)
                anchor()
                if state == 3:
                    return True
                if state not in (1, 2, 5):
                    raise RuntimeError(f"触发后状态异常 {state}")
                self.heartbeat()
                return False

            self.wait(done, c.timeout_s, "单次测量超时")
            row["observed_s"] = self.clock.monotonic() - self.t0
            self.capture(row)
            # Reads are sequential. Bracket the event using strictly earlier
            # and later loops, rather than assigning the PC polling timestamp.
            for event in ("first", "confirm"):
                tick = row[event + "_loop"]
                if not anchors[0][0] < tick < anchors[-1][0]:
                    raise RuntimeError("测点循环号超出本次观测窗口")
                row[event + "_after_s"] = max(lo for k, lo, hi in anchors if k < tick)
                row[event + "_before_s"] = min(hi for k, lo, hi in anchors if k > tick)
            armed = False
        finally:
            # Never auto-return or re-arm on a fault. An ACK failure must not
            # prevent the independent Stop attempt after an uncertain Begin.
            issues = []
            if armed:
                try:
                    self.send("AGenData[101]=99")
                except Exception as exc:
                    issues.append(str(exc))
            if begun:
                try:
                    self.stop(row)
                except Exception as exc:
                    issues.append(str(exc))
            if armed:
                try:
                    self.wait(lambda: self.read(101) == 0 and self.read(102) in (0, 3, 4),
                              .5, "中止未确认")
                except Exception as exc:
                    issues.append(str(exc))
            try:
                if self.read("AMotionStat") == 0:
                    self.set("APTPKeepMoving", 0)
                else:
                    issues.append("规划器未停，未恢复 PTPKeepMoving")
            except Exception as exc:
                issues.append(str(exc))
            # Diagnostics only after the Stop attempt. Never reuse stale
            # contact coordinates when a cycle failed before confirmation.
            if row.get("fault") and row["stop_confirmed"]:
                try:
                    self.expect(102, 4)
                    self.expect(159, row["seq"])
                    row["peak_drop_mv"] = self.read(138)
                    if self.read(140) == 1:
                        row.update({name: self.read(k) for k, name in EVENT.items()})
                except Exception as exc:
                    issues.append(f"故障记录不完整 {exc}")
            row["cleanup"] = " / ".join(issues)
        if row["cleanup"] or not row["stop_confirmed"]:
            raise RuntimeError("停机或退出检查失败")
        if abs(row["return_pos"] - c.start) > 5:
            raise RuntimeError("回程未到起点")
        self.clear_window(row["zero_mv"])
        self.check_task()
        self.expect(108, row["seq"])
        self.expect(102, 3)
        self.send("AGenData[101]=13")
        self.wait(lambda: self.state(row) == 0, 1, "测点 ACK 未确认")


def run_taps(link, config: TapConfig, output: Path, *, clock=time):
    """执行有限次触发回撤。调用方管理连接。只接受已运行且空闲的 Tap V1 任务。"""
    return _run(_Trial(link, config, clock), output)


def _run(trial, output, *, speed_max=200):
    config, clock, link = trial.cfg, trial.clock, trial.link
    config.validate(speed_max=speed_max)
    output = Path(output)
    if output.suffix.lower() != ".csv":
        raise ValueError("输出应为新的 CSV 文件")
    reference = config.clear_zero_mv
    with output.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, (*COLUMNS, *trial.extra_columns, *asdict(config)))
        writer.writeheader()
        stream.flush()
        for _ in range(config.count):
            row = dict(asdict(config), status="invalid", stop_confirmed=False,
                       source=getattr(link, "data_source", "link"))
            try:
                trial.one(row, reference)
                reference = row["zero_mv"]
                row["status"] = "ok"
            except BaseException as exc:
                row["detail"] = str(exc) or type(exc).__name__
                if row.get("cleanup"):
                    exc.add_note(row["cleanup"])
                raise
            finally:
                row["finished_s"] = clock.monotonic() - trial.t0
                writer.writerow(row)
                stream.flush()
