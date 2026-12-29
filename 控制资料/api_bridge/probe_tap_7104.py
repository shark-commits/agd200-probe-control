"""7104 独立入口。复用 7103 的动作、停机及 ACK 流程，不自动连接设备。"""
import csv
import time
from pathlib import Path

from probe_tap import _Trial, _run

REVISION = 7104
SNAPSHOT = ("fault_count", "fault_min", "fault_max", "fault_state",
            "fault_code", "fault_z_est", "fault_drop_mv", "fault_loop",
            "fault_seq", "fault_command", "fault_motion", "fault_ready",
            "fault_detail", "fault_posref")
FRAME = ("seq", "t_s", "loop", "state", "pos", "drop_mv", "motion", "poserr",
         "loop_end")


class Trial7104(_Trial):
    revision = REVISION
    extra_columns = ("revision", "snapshot_error", *SNAPSHOT)

    def __init__(self, link, config, clock, trace=None):
        super().__init__(link, config, clock)
        self.trace = trace

    def window_ready(self):
        # GD168 describes fill only. GD171 qualifies the current eight samples.
        return self.read(171) == 1

    def state(self, row):
        state = super().state(row)
        if self.trace is not None and "fire_s" in row:
            self.trace.append((row["seq"], self.clock.monotonic() - self.t0,
                               self.read(104), state, self.read(124), self.read(121),
                               self.read(126), self.read(123), self.read(104)))
        return state

    def one(self, row, reference):
        row["revision"] = REVISION
        try:
            super().one(row, reference)
        except BaseException:
            # Only read after the base class has attempted to stop. A host timeout
            # can leave a separate controller abort code, preserve both causes.
            if "seq" in row and "cleanup" in row:
                try:
                    self.check_task()
                    if self.read(102) == 4:
                        self.expect(190, 1)
                        self.expect(199, row["seq"])
                        snapshot = {k: self.read(i) for i, k in enumerate(SNAPSHOT, 191)}
                        self.expect(190, 1)
                        self.expect(102, 4)
                        self.expect(107, snapshot["fault_code"])
                        if snapshot["fault_seq"] != row["seq"]:
                            raise RuntimeError("快照序号不一致")
                        row.update(snapshot)
                except Exception as exc:
                    row["snapshot_error"] = str(exc)
            raise


def run_taps(link, config, output, *, clock=time, trace_path=None):
    """输出为新建事件 CSV。可选轨迹文件按测点分批落盘，失败也保留已读帧。"""
    if trace_path is None:
        return _run(Trial7104(link, config, clock), output)
    trace_path = Path(trace_path)
    if trace_path.resolve() == Path(output).resolve() or trace_path.suffix.lower() != ".csv":
        raise ValueError("轨迹 CSV 须与事件文件分开")
    config.validate()
    with trace_path.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(FRAME)
        stream.flush()

        class Recorder(Trial7104):
            def one(self, row, reference):
                try:
                    super().one(row, reference)
                finally:
                    writer.writerows(self.trace)
                    stream.flush()
                    self.trace.clear()

        return _run(Recorder(link, config, clock, []), output)
