"""Tap V1 regression tests against the actual UPL source, never a device."""
import csv
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from probe_tap import run_taps
from tap_demo import DEMO, VirtualBench


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.b = VirtualBench()
        self.s = self.b.sim
        self.g, self.a = self.s.g, self.b.axis
        self.g[110:120] = [-300, 140, -100, -50, 12, 90, 6, 200, 500, 1]
        self.g[141:143] = [20, -500]
        self.g[163:166] = [30, 100000, 100000]

    def arm(self):
        self.a["APTPKeepMoving"] = 1
        self.g[101], self.g[103] = 11, 1
        self.s.tick()

    def fire(self):
        self.arm()
        self.assertEqual(self.g[102], 5)
        self.assertEqual(self.s.writes, [])
        self.a["AMotionStat"] = 1
        for _ in range(8):
            self.s.tick()
        self.g[101] = 12
        self.s.tick()
        self.assertEqual(self.s.writes, [("AAbsTrgt", -160)])

    def sample(self, pos, drop):
        self.a.update(APosRef=pos, APosErr=1)
        self.a["AAInPort[1]"] = -50 - drop
        self.s.tick()

    def contact(self):
        for i in range(4):
            self.sample(-220 + i, 16 + i)

    def test_early_fire(self):
        self.arm()
        self.a["AMotionStat"] = 1
        self.g[101] = 12
        self.s.tick()
        self.assertEqual(self.g[107], 9)
        self.assertFalse(self.s.writes)

    def test_arm_position_drift(self):
        self.arm()
        self.a["AMotionStat"] = 1
        for err in range(-3, 4):
            self.a["APosErr"] = err
            self.s.tick()
        self.assertEqual(self.g[107], 9)
        self.assertFalse(self.s.writes)

    def test_return_position_drift(self):
        self.fire()
        self.contact()
        self.a.update(APosRef=-300, AVelRef=0)
        for err in range(-3, 5):
            self.a["APosErr"] = err
            self.s.tick()
        self.assertEqual(self.g[102], 2)
        self.assertLess(self.g[129], 8)

    def test_boot_ignores_v5_and_fire_without_arm(self):
        self.g[1] = 1
        self.g[101] = 12
        self.s.tick()
        self.assertEqual(self.s.writes, [])
        self.assertEqual(self.g[102], 0)

    def test_arm_rejects_wrong_sequence_missing_clearance_and_unsafe_bounds(self):
        for index, value in ((119, 2), (111, 170), (112, 0), (141, 5), (117, 201),
                             (115, 301), (116, 12), (113, -90), (163, 1)):
            with self.subTest(index=index):
                self.setUp()
                self.g[index] = value
                self.arm()
                self.assertEqual(self.g[102], 4)
                self.assertFalse(self.s.writes)

    def test_latch_only_unbroken_run_and_retract_on_fourth(self):
        self.fire()
        for drop in (15, 18, 14, 12):
            self.sample(-230, drop)
            self.assertFalse(self.s.writes)
        self.g[110] = -250  # modifying the host mailbox does not change the snapshot
        self.contact()
        self.assertEqual(self.g[102], 2)
        self.assertEqual(self.s.writes, [("AAbsTrgt", -300)])
        self.assertEqual(self.g[130:132], [-221, 16])
        self.assertEqual(self.g[134:136], [-218, 19])
        self.assertEqual(self.g[136] - self.g[132], 3)
        self.assertEqual((self.g[133], self.g[137]), (-220, -217))

    def test_fourth_sample_fault_precedes_point_and_cannot_restart(self):
        for drop, pos, cmd, fault in ((90, -210, 0, 1), (-90, -210, 0, 1),
                                      (18, -100, 0, 3), (18, -210, 99, 5),
                                      (18, -500, 0, 3), (18, -295, 0, 9)):
            with self.subTest(fault=fault):
                self.setUp()
                self.fire()
                for _ in range(3):
                    self.sample(pos if fault == 9 else -220, 15)
                self.g[101] = cmd
                self.sample(pos, drop)
                self.assertEqual((self.g[102], self.g[107], self.g[108]), (4, fault, 0))
                self.assertTrue(all(target <= pos for _, target in self.s.writes))
                for cmd in (11, 12, 13):
                    self.g[101] = cmd
                    self.s.tick()
                    self.assertEqual(self.g[102], 4)
                    self.assertFalse(self.s.writes)

    def test_no_contact_at_end_is_not_a_valid_point(self):
        self.fire()
        self.sample(-160, 13)
        self.assertEqual(self.g[102], 1)
        self.sample(-160, 8)
        self.assertEqual((self.g[107], self.g[108]), (2, 0))

    def test_heartbeat_expires_without_host(self):
        self.fire()
        for _ in range(85):
            self.sample(-245, 0)
        self.assertEqual(self.g[107], 6)
        self.assertEqual(self.a["AAbsTrgt"], -245)

    def test_drive_stop_and_faults_never_fire_another_target(self):
        for key, value in (("AMotionStat", 9), ("AMotorOn", 0), ("AConFlt", 17),
                           ("ARelTrgt", 4), ("AMotionStat", 0)):
            with self.subTest(key=key):
                self.setUp()
                self.fire()
                self.a[key] = value
                self.sample(-215, 15)
                self.assertEqual(self.g[107], 8)
                self.assertFalse(self.s.writes)

    def test_return_requires_consecutive_position_motion_and_clear_signal(self):
        self.fire()
        self.contact()
        for pos, stat, drop in ((-270, 1, 0), (-270, 33, 0), (-300, 33, -7),
                               (-300, 1, 7)):
            self.a["AMotionStat"] = stat
            for _ in range(10):
                self.sample(pos, drop)
            self.assertEqual(self.g[102], 2)
        for _ in range(7):
            self.sample(-300, 0)
        self.assertEqual(self.g[102], 2)
        self.sample(-300, 0)
        self.assertEqual((self.g[102], self.g[108]), (3, 1))
        saved = self.g[130:139]
        for cmd in (11, 12, 13):
            self.g[101] = cmd
            self.s.tick()
            self.assertEqual(self.g[102], 3)
            self.assertEqual(self.g[130:139], saved)
            self.assertFalse(self.s.writes)

    def test_stuck_return_times_out(self):
        self.g[118] = 15
        self.fire()
        self.contact()
        for _ in range(18):
            self.sample(-218, 16)
        self.assertEqual((self.g[107], self.g[108]), (7, 0))

    def test_unexpected_start_while_retracting_latches_fault(self):
        self.fire()
        self.contact()
        self.g[101] = 12
        self.sample(-226, 10)
        self.assertEqual((self.g[102], self.g[107], self.g[108]), (4, 10, 0))
        self.assertNotIn(("AAbsTrgt", -160), self.s.writes)

    def test_substituted_target_or_profile_is_rejected(self):
        for key, value in (("AAbsTrgt", -150), ("ADecel", 999), ("ASpeed", 999)):
            with self.subTest(key=key):
                self.setUp()
                self.fire()
                self.a[key] = value
                self.sample(-240, 0)
                self.assertEqual((self.g[107], self.a["AAbsTrgt"]), (8, -240))


class TrialTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "taps.csv"
        self.b = VirtualBench()

    def rows(self):
        with self.path.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def execute(self, **options):
        run_taps(self.b, replace(DEMO, **options), self.path, clock=self.b)

    def test_stationary_jitter(self):
        step = self.b.step
        def jitter():
            a = self.b.axis
            if a["APosRef"] == DEMO.start and a["AAbsTrgt"] == DEMO.start:
                a["AVelRef"] = (104, -52, 52, 0)[self.b.ticks % 4]
                a["APosErr"] = (-2, 2, -1, 1, 0)[self.b.ticks % 5]
                a["APos"] = DEMO.start - a["APosErr"]
                a["AAInPort[1]"] = DEMO.clear_zero_mv
                self.b.ticks += 1
                self.b.sim.tick()
            else:
                step()
        self.b.step = jitter
        self.execute(count=1)
        self.assertEqual(self.rows()[0]["status"], "ok")

    def test_preflight_drift(self):
        read = self.b.rd
        poses = iter(range(-304, -295))
        self.b.rd = lambda key: str(next(poses)) if key == "APos" else read(key)
        with self.assertRaisesRegex(RuntimeError, "极差"):
            self.execute()
        self.assertFalse(self.b.commands)

    def test_old_revision(self):
        self.b.sim.g[100] = 7102
        with self.assertRaisesRegex(RuntimeError, "7103"):
            self.execute()
        self.assertFalse(self.b.commands)

    def begin_in_state(self, status):
        original = self.b.wr
        def write(cmd):
            result = original(cmd)
            if cmd == "ABegin":
                self.b.axis["AMotionStat"] = status
            return result
        self.b.wr = write

    def test_active_ptp_through_fire_and_return(self):
        for status in (1, 17, 33, 65):
            with self.subTest(status=status):
                self.b = VirtualBench()
                self.path = self.path.with_name(f"active{status}.csv")
                self.begin_in_state(status)
                self.execute(count=1)
                self.assertEqual(self.rows()[0]["status"], "ok")
                self.assertEqual(len(self.b.events), 1)
                self.assertEqual(self.b.axis["AMotionStat"], 0)

    def test_stop_or_unknown_bit_does_not_fire(self):
        for status in (9, 41, 513, 0):
            with self.subTest(status=status):
                self.b = VirtualBench()
                self.path = self.path.with_name(f"blocked{status}.csv")
                self.begin_in_state(status)
                with self.assertRaises((RuntimeError, TimeoutError)):
                    self.execute(count=1)
                self.assertNotIn("AGenData[101]=12", self.b.commands)
                self.assertFalse(self.b.targets)
                self.assertIn("AStop", self.b.commands)

    def test_33_does_not_bypass_idle_check(self):
        self.b.axis["AMotionStat"] = 33
        with self.assertRaisesRegex(RuntimeError, "AMotionStat"):
            self.execute()
        self.assertFalse(self.b.commands)

    def test_repeated_moving_surface_end_to_end(self):
        self.execute()
        rows = self.rows()
        self.assertEqual([int(r["seq"]) for r in rows], list(range(1, 6)))
        self.assertEqual(self.b.targets, [("AAbsTrgt", -160), ("AAbsTrgt", -300)] * 5)
        self.assertEqual(self.b.commands.count("AStop"), 5)
        self.assertEqual(len(self.b.events), 5)
        self.assertGreater(len({r["first_z_est"] for r in rows}), 1)
        for r, (first, confirm, t) in zip(rows, self.b.events):
            self.assertEqual(r["status"], "ok")
            self.assertEqual(int(r["return_pos"]), DEMO.start)
            self.assertEqual((int(r["first_z_est"]), int(r["confirm_z_est"])), (first, confirm))
            self.assertTrue(float(r["confirm_after_s"]) <= t <= float(r["confirm_before_s"]))
        self.assertEqual(self.b.sim.g[102], 0)

    def test_no_writes_on_wrong_program_or_mode(self):
        for key, value in (("AMotionMode", 0), ("ARelTrgt", 10), ("AAccel", 500),
                           ("ARevPLim", -305), ("AMotorOn", 0), ("AProgStat[1]", 0)):
            with self.subTest(key=key):
                self.b = VirtualBench()
                self.path = self.path.with_name(key + ".csv")
                self.b.axis[key] = value
                with self.assertRaises(RuntimeError):
                    self.execute()
                self.assertFalse(self.b.commands)
        self.b = VirtualBench()
        self.b.sim.g[100] = 5
        self.path = self.path.with_name("v5.csv")
        with self.assertRaises(RuntimeError):
            self.execute()
        self.assertFalse(self.b.commands)

    def test_malformed_reads_abort_before_motion(self):
        for i, raw in enumerate(("ERR 21", "", "nan", "bad 0", "0.2")):
            self.path = self.path.with_name(f"invalid{i}.csv")
            with patch.object(self.b, "rd", return_value=raw), self.assertRaises(RuntimeError):
                self.execute()
            self.assertFalse(self.b.commands)

    def test_bad_config_and_file_collision(self):
        for bad in (dict(count=0), dict(speed=-1), dict(timeout_s=float("nan")),
                    dict(guard_margin=60), dict(threshold_mv=90), dict(travel=20)):
            with self.assertRaises(ValueError):
                self.execute(**bad)
        self.path.write_text("preserve", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            self.execute()
        self.assertEqual(self.path.read_text(), "preserve")
        self.assertFalse(self.b.commands)

    def test_air_miss_stops_and_records_failure(self):
        self.b.voltage = lambda: DEMO.clear_zero_mv
        with self.assertRaisesRegex(RuntimeError, "未确认接触"):
            self.execute()
        row, = self.rows()
        self.assertEqual((row["status"], row["fault"], row["stop_confirmed"]),
                         ("invalid", "2", "True"))
        self.assertEqual(self.b.commands.count("ABegin"), 1)

    def test_failed_abort_still_attempts_stop(self):
        wr = self.b.wr
        def reject(cmd):
            if cmd == "AGenData[101]=99":
                raise OSError("abort rejected")
            return wr(cmd)
        self.b.wr = reject
        with self.assertRaises(TimeoutError):
            self.execute(timeout_s=.1)
        self.assertIn("AStop", self.b.commands)
        self.assertIn("abort rejected", self.rows()[0]["cleanup"])

    def test_stop_failure_blocks_next_point_and_ack(self):
        wr = self.b.wr
        self.b.wr = lambda cmd: "ERR 21" if cmd == "AStop" else wr(cmd)
        with self.assertRaisesRegex(RuntimeError, "停机"):
            self.execute()
        self.assertEqual(self.b.commands.count("ABegin"), 1)
        self.assertNotIn("AGenData[101]=13", self.b.commands)
        self.assertEqual(self.rows()[0]["stop_confirmed"], "False")

    def test_failed_separation_check_never_rezeros(self):
        rd = self.b.rd
        def drift(key):
            if key == "AAInPort[1]" and "AStop" in self.b.commands:
                return "-70"
            return rd(key)
        self.b.rd = drift
        with self.assertRaisesRegex(RuntimeError, "压降未恢复"):
            self.execute()
        self.assertNotIn("AGenData[101]=13", self.b.commands)
        self.assertEqual(self.rows()[0]["status"], "invalid")

    def test_overload_diagnostic_not_published_as_a_point(self):
        self.b.voltage = lambda: -50 if self.b.axis["APos"] < -220 else -160
        with self.assertRaisesRegex(RuntimeError, "压降越界"):
            self.execute()
        row, = self.rows()
        self.assertEqual((row["status"], row["peak_drop_mv"], row["confirm_z_est"]),
                         ("invalid", "110", ""))
        self.assertEqual(row["source"], "synthetic")

    def test_interrupt_after_begin_attempts_stop(self):
        wr = self.b.wr
        def interrupt(cmd):
            result = wr(cmd)
            if cmd == "ABegin":
                raise KeyboardInterrupt()
            return result
        self.b.wr = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.execute()
        self.assertIn("AStop", self.b.commands)
        self.assertNotIn("AGenData[101]=12", self.b.commands)
        self.assertEqual(self.rows()[0]["status"], "invalid")


if __name__ == "__main__":
    unittest.main()
