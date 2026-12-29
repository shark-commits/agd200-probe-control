"""Tap 7105. Fixed, already verified start only. No connection or motion on import."""
import csv
import hashlib
import json
import time
from pathlib import Path

from probe_tap import PTP_ACTIVE, _run
from probe_tap_7104 import FRAME, Trial7104

REVISION = 7105
FIRE = "AGenData[101]=12"
FIRE_FIELDS = ("upl_fire_loop", "upl_fire_min", "upl_fire_max", "upl_fire_streak",
               "ready_losses", "qualified_loop")


def drift(z, limit=4):
    """Conservative diagnostic guard, not a velocity estimate."""
    return (abs(z[-1] - z[0]) >= limit and
            (z == sorted(z) or z == sorted(z, reverse=True)))


def fingerprints():
    here = Path(__file__).resolve().parent
    src = here.parents[1] / "07_控制器程序" / "probe_tap_7105.pup2"
    paths = [src, here / "probe_tap.py", here / "probe_tap_7104.py", Path(__file__)]
    return json.dumps({p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in paths}, separators=(",", ":"))


class Trial7105(Trial7104):
    revision = REVISION
    extra_columns = (*Trial7104.extra_columns, "point", "point_start_s", "point_elapsed_s",
                     "host_ready_loop", "host_fire_loop", "host_rechecks", *FIRE_FIELDS,
                     "arm_window", "arm_read_error", "clear_samples", "stop_samples", "stop_range",
                     "stop_delta", "stop_span_s", "device_revision", "local_source_sha256")

    def __init__(self, link, config, clock, trace=None):
        super().__init__(link, config, clock, trace)
        self.point = 0
        self.hashes = fingerprints()

    def now(self):
        return self.clock.monotonic() - self.t0

    def one(self, row, reference):
        self.point += 1
        self.row = row
        self.clears, self.stops = [], []
        row.update(point=self.point, point_start_s=self.now(), host_rechecks=0,
                   local_source_sha256=self.hashes)
        try:
            super().one(row, reference)
        finally:
            row["revision"] = self.revision  # Parent labels 7104 unconditionally.
            row["point_elapsed_s"] = self.now() - row["point_start_s"]
            row["clear_samples"] = json.dumps(self.clears, separators=(",", ":"))
            row["stop_samples"] = json.dumps(self.stops, separators=(",", ":"))

    def check_task(self):
        self.expect("AProgStat[1]", 1)
        self.expect("AProgError[1]", 0)
        version = self.row["device_revision"] = self.read(100)
        if version != REVISION:
            raise RuntimeError(f"需要 {REVISION}，设备版本 {version}")

    def clear_window(self, reference):
        c = self.cfg
        samples = []
        self.clears.append(samples)
        for _ in range(9):
            self.expect("AMotionStat", 0)
            pos, value = self.read("APos"), self.read("AAInPort[1]")
            samples.append([self.now(), pos, value])
            if abs(pos - c.start) > 6 or abs(value - reference) > c.release_mv:
                raise RuntimeError("起点位置或压降未恢复，禁止重新调零")
            if abs(value - c.clear_zero_mv) > c.release_mv:
                raise RuntimeError("偏离整组悬空参考，禁止累计重置零点")
            z = [s[1] for s in samples]
            if max(z) - min(z) > 6:
                raise RuntimeError("悬空位置窗超过 6 counts")
            self.clock.sleep(.01)
        if drift(z, self.read(210)):
            raise RuntimeError("悬空位置单向变化，禁止调零")
        return sorted(s[2] for s in samples)[4]

    def window_ready(self):
        tick = self.read(104)
        if self.read(173) != 3:
            return False
        self.row["host_ready_loop"] = tick
        return True

    def send(self, command):
        if command == FIRE:
            # The inherited host stamps fire_s before send. Replace it with the
            # actual attempt time. Never retry an issued or uncertain command.
            row = self.row
            row.pop("fire_s", None)
            until = self.clock.monotonic() + .5

            def fresh():
                if self.state(row) != 5:
                    raise RuntimeError("FIRE 前 ARM 状态丢失")
                self.expect(101, 0)
                self.expect(159, row["seq"])
                if self.read("AMotionStat") not in PTP_ACTIVE:
                    raise RuntimeError("FIRE 前 PTP 状态无效")
                self.heartbeat()
                tick = self.read(104)
                if tick < row["host_ready_loop"]:
                    raise RuntimeError("FIRE 前循环号回退")
                if self.read(173) != 3:
                    row["host_rechecks"] += 1
                    return False
                row["host_fire_loop"] = tick
                return True
            self.wait(fresh, .5, "FIRE 前未重新就绪，未发指令")
            if self.clock.monotonic() >= until:
                raise TimeoutError("FIRE 复核超时，未发指令")
            row["fire_s"] = self.now()
        super().send(command)

    def stop(self, row):
        self.send("AStop")
        self.wait(lambda: self.read("AMotionStat") == 0, 2, "AStop 后仍未停稳")
        z = []
        for i in range(11):
            if i:
                self.clock.sleep(.01)
            self.expect("AMotionStat", 0)
            z.append(self.read("APos"))
            self.stops.append([self.now(), z[-1]])
        row.update(return_pos=z[-1], stop_range=max(z)-min(z), stop_delta=z[-1]-z[0],
                   stop_span_s=self.stops[-1][0]-self.stops[0][0])
        if row["stop_range"] > 8 or drift(z, self.read(210)):
            try:
                self.record_arm(row)
            except Exception as exc:
                row["arm_read_error"] = str(exc)
            raise RuntimeError("停机位置窗不合格，禁止确认")
        self.check_drive()
        row["stop_confirmed"] = True
        self.record_arm(row)

    def record_arm(self, row):
        # Stable after result/fault only. Read before ACK, never delay AStop.
        state = self.read(102)
        if state not in (3, 4) and "confirm_loop" in row:
            raise RuntimeError("停止后没有稳定的测点结果")
        if state in (3, 4):
            self.expect(159, row["seq"])
            info = {name: self.read(i) for i, name in enumerate(FIRE_FIELDS, 174)}
            z = [self.read(i) for i in range(180, 188)]
            self.expect(159, row["seq"])
            row.update(info)
            if info["upl_fire_loop"]:
                row["arm_window"] = json.dumps(z)
            self.expect(102, state)
            if state == 3:
                if not (0 < info["qualified_loop"] <= info["upl_fire_loop"]
                        and row["host_fire_loop"] <= info["upl_fire_loop"]
                        and info["upl_fire_streak"] == 3
                        and min(z) == info["upl_fire_min"] and max(z) == info["upl_fire_max"]
                        and max(z) - min(z) <= self.read(212) and not drift(z)):
                    raise RuntimeError("FIRE 锁存不一致，禁止确认")


def run_taps(link, config, output, *, clock=time, trace_path=None):
    """One fixed-start batch. Uses the caller's exclusive session; never seeks a new start."""
    config.validate(speed_max=2000)
    if trace_path is None:
        return _run(Trial7105(link, config, clock), output, speed_max=2000)
    path = Path(trace_path)
    if path.resolve() == Path(output).resolve() or path.suffix.lower() != ".csv":
        raise ValueError("轨迹文件须为独立 CSV")
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("point", *FRAME))
        f.flush()

        class Recorder(Trial7105):
            def one(self, row, reference):
                try:
                    super().one(row, reference)
                finally:
                    writer.writerows((self.point, *frame) for frame in self.trace)
                    f.flush()
                    self.trace.clear()

        return _run(Recorder(link, config, clock, []), output, speed_max=2000)
