"""No driver imports or controller access. Test the host with a scripted fake."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tap_find_and_repeat_7105 as app


class Link:
    def __init__(self):
        self.v = {"APos": -20000, "APosRef": -20000, "AMotorOn": 1,
                  "AGenData[100]": 7105, "AProgStat[1]": 1, app.STAT: 2}
        self.commands = []
        self.drops = [50]
        self.phase = "idle"
        self.fail = None
        self.stuck = False
        self.fault = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def rd(self, k):
        if k == "AAInPort[1]" and self.phase != "idle":
            value = self.drops.pop(0) if self.drops else 0
            if isinstance(value, BaseException):
                raise value
            return str(-value)
        if k == "AConFlt" and self.phase == "find":
            return str(self.fault)
        return str(self.v.get(k, 0))

    def wr(self, cmd):
        self.commands.append(cmd)
        if cmd == self.fail:
            return "ERR 21"
        if "=" in cmd:
            k, v = cmd.split("=")
            self.v[k] = int(v)
        if cmd == "ABegin":
            self.phase = "find"
            self.v["AMotionStat"] = 1
        if cmd == "AStop":
            self.phase = "stop"
            self.v["AMotionStat"] = int(self.stuck)
        return "OK"


class FindTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.file = self.folder / "test.csv"
        self.link = Link()
        self.args = SimpleNamespace(upper=-25000, find_travel=10000, release=30,
                                    speed=200, threshold=50, protect=300)
        self.enterContext(patch.object(app.time, "sleep"))

    def find(self):
        return app.find_surface(self.link, -20000, 0, self.file, self.args)

    def test_equal_trigger_after_below(self):
        self.link.drops = [49, 50]
        hit, rows = self.find()
        self.assertEqual(hit["drop_mv"], 50)
        self.assertEqual([r["phase"] for r in rows], ["find", "find", "stop"])
        self.assertEqual(self.link.commands.count("AStop"), 1)

    def test_protect_inclusive_both_signs(self):
        for mv in (300, 323, -300):
            self.link = Link()
            self.link.drops = [mv]
            with self.assertRaisesRegex(RuntimeError, "保护阈值"):
                self.find()
            self.assertIn(str(mv), self.file.read_text(encoding="utf-8-sig"))
            self.assertEqual(self.link.commands.count("AStop"), 1)

    def test_stop_phase_overload(self):
        self.link.drops = [52, 323]
        with self.assertRaisesRegex(RuntimeError, "停止期间压降"):
            self.find()

    def test_fault_at_contact(self):
        self.link.fault = 1019
        with self.assertRaisesRegex(RuntimeError, "1019"):
            self.find()
        self.assertEqual(self.link.commands[-1], "AStop")

    def test_bad_configuration_no_commands(self):
        self.args.protect = 50
        with self.assertRaises(ValueError):
            self.find()
        self.assertFalse(self.link.commands)

    def test_read_failure_attempts_stop(self):
        self.link.drops = [1, OSError("lost")]
        with self.assertRaises(OSError):
            self.find()
        self.assertEqual(self.link.commands[-1], "AStop")
        self.assertTrue(self.file.exists())

    def test_errors_abort(self):
        for command in ("ABegin", "AStop"):
            self.link = Link()
            self.link.fail = command
            with self.assertRaisesRegex(RuntimeError, command):
                self.find()
            self.assertEqual(self.link.commands[-1], "AStop")

    def test_timeout(self):
        with patch.object(app.time, "monotonic", side_effect=[0,181,182,183,184]):
            with self.assertRaisesRegex(TimeoutError, "未接触"):
                self.find()
        self.assertEqual(self.link.commands[-1], "AStop")

    def test_stop_timeout(self):
        self.link.stuck = True
        with patch.object(app.time, "monotonic", side_effect=[0,1,2,3,9]):
            with self.assertRaisesRegex(TimeoutError, "未确认停止"):
                self.find()

    def test_seek_failure_requests_stop(self):
        self.link.fault = 1019
        with self.assertRaisesRegex(RuntimeError, "换位时驱动异常"):
            app.seek_start(self.link, -19000, 200)
        self.assertEqual(self.link.commands[-1], "AStop")

    def test_no_fault_reset(self):
        self.link.v["AGenData[102]"] = 4
        with self.assertRaises(RuntimeError):
            app.ack_or_abort(self.link)
        self.assertFalse(self.link.commands)

    def main_with_fake(self, callback):
        with patch.dict(sys.modules, {"agd_link": SimpleNamespace(Link=lambda: self.link)}), \
                patch.object(sys, "argv", ["test", "--count", "3"]), \
                patch.object(app, "DATA", self.folder), patch.object(app, "seek_start"), \
                patch.object(app, "run_taps", side_effect=callback):
            app.main()

    def test_abort_does_not_start_batch(self):
        self.link.drops = [323]
        with self.assertRaisesRegex(RuntimeError, "保护阈值"):
            self.main_with_fake(lambda *a, **kw: self.fail("started batch"))
        log = json.loads(next(self.folder.glob("*.json")).read_text(encoding="utf8"))
        self.assertEqual((log["stage"], log["points"]), ("find", []))

    def test_point_and_seq_including_failed_point(self):
        seqs = iter([41, 42, 43])

        def emit(link, cfg, out, trace_path):
            seq = next(seqs)
            app.write_rows(out, [dict(point=1, seq=seq, first_z_est=-16001, peak_drop_mv=96,
                                      finished_s=3.7, status="invalid" if seq == 43 else "ok")])
            app.write_rows(trace_path, [dict(point=1, seq=seq, t_s=t, pos=-16001, drop_mv=96)
                                        for t in (1, 2)])
            if seq == 43:
                raise RuntimeError("invalid")

        self.main_with_fake(emit)
        files = [p for p in self.folder.glob("*.csv") if "find_trace" not in p.name]
        self.assertEqual(len(files), 2)
        for file in files:
            with file.open(encoding="utf-8-sig") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(reader.fieldnames.count("point"), 1)
                pairs = [(r["point"], r["seq"]) for r in reader]
                self.assertEqual(pairs, [(str(i), str(40+i)) for i in range(1,4)
                                         for _ in range(2 if "_trace" in file.name else 1)])
        doc = json.loads(next(self.folder.glob("*.json")).read_text(encoding="utf8"))
        self.assertEqual((doc["stats"]["attempted"], doc["stats"]["ok"]), (3,2))
