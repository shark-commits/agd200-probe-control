"""AGD200 只读逐字段延迟测量，使用记录器的实际字段顺序。"""
import argparse
import csv
import math
import statistics
import time
from datetime import datetime
from pathlib import Path

from agd_link import Link
from check_ready import panel_processes, port_open
from probe_record import DATA_DIR, num, read_all
from upl_build import verify_server_listener


class TimedReader:
    def __init__(self, link, timings, origin):
        self.link = link
        self.timings = timings
        self.origin = origin
        self.row = 0

    def rd(self, key):
        start = time.perf_counter()
        status = "ok"
        try:
            response = self.link.rd(key)
            try:
                num(response)
            except (ValueError, TypeError, OverflowError):
                status = "error_response"
            return response
        except Exception:
            status = "exception"
            raise
        finally:
            end = time.perf_counter()
            self.timings.append((self.row, key, start-self.origin, (end-start)*1000, status))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--interval", type=float, default=0.05)
    args = ap.parse_args(argv)
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        ap.error("seconds 必须为有限正数")
    if not math.isfinite(args.interval) or args.interval < 0:
        ap.error("interval 必须为有限非负数")
    hits, error = panel_processes()
    if error or hits:
        raise RuntimeError("面板状态不允许连接: %s" % (error or hits))
    if port_open(399):
        verify_server_listener()

    output = Path(DATA_DIR)
    output.mkdir(parents=True, exist_ok=True)
    path = output / ("连接逐字段耗时_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".csv")
    timings = []
    failure = None
    try:
        with Link() as link:
            origin = time.perf_counter()
            reader = TimedReader(link, timings, origin)
            while time.perf_counter() - origin < args.seconds:
                reader.row += 1
                read_all(reader)
                time.sleep(args.interval)
    except Exception as exc:
        failure = exc
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["row", "key", "start_s", "duration_ms", "status"])
        writer.writerows(timings)
    print("逐字段记录:", path)
    for key in dict.fromkeys(row[1] for row in timings):
        durations = sorted(row[3] for row in timings if row[1] == key)
        p95 = durations[math.ceil(len(durations)*.95)-1]
        print(f"{key:16} n={len(durations):4} 中位={statistics.median(durations):7.2f}ms "
              f"P95={p95:7.2f}ms 最大={durations[-1]:7.2f}ms")
    if failure:
        print("失败:", repr(failure))
        for note in getattr(failure, "__notes__", ()):
            print(note)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
