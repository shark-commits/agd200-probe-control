import csv
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from tap_demo import VirtualBench, DEMO, SOURCE
from tap_sim import TapSim
from probe_tap_7104 import run_taps


class Tap7104(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.events = Path(folder.name) / 'events.csv'
        self.trace = Path(folder.name) / 'frames.csv'
        self.b = VirtualBench()
        self.s = self.b.sim = TapSim(SOURCE.with_name("probe_tap_7104.pup2"))
        self.s.axis = self.b.axis
        self.g = self.s.g

    def run_points(self, count=1):
        run_taps(self.b, replace(DEMO, count=count), self.events,
                 clock=self.b, trace_path=self.trace)

    def rows(self, path):
        with path.open(encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def arm(self):
        self.g[110:120] = [-300, 140, -100, -50, 12, 90, 6, 200, 500, 1]
        self.g[141:143] = [20, -500]
        self.g[163:166] = [30, 100000, 100000]
        self.b.axis["APTPKeepMoving"] = 1
        self.g[101], self.g[103] = 11, 1
        self.s.tick()
        self.b.axis["AMotionStat"] = 33

    def tick(self, offset):
        self.b.axis["APosErr"] = -offset
        self.s.tick()

    def test_exact_window(self):
        self.arm()
        samples = [-2, 4] + [0]*9 + [-3, 3] + [1]*8
        for i, value in enumerate(samples):
            self.tick(value)
            w = samples[max(0,i-7):i+1]
            self.assertEqual(self.g[168:172], [len(w), -300+min(w), -300+max(w),
                                               int(len(w)==8 and max(w)-min(w)<=4)])
            self.assertEqual(self.g[102], 5)
            self.assertFalse(self.s.writes)

    def test_fire_after_window_invalidated(self):
        self.arm()
        for _ in range(8):
            self.tick(-2)
        self.g[101] = 12
        self.tick(4)
        self.assertEqual(self.g[102], 4)
        self.assertEqual(self.g[190:198], [1,8,-302,-296,5,9,-296,0])
        self.assertEqual(self.g[199:204], [1,12,33,0,96])
        saved = self.g[190:205]
        self.tick(0)
        self.assertEqual(saved, self.g[190:205])
        self.assertFalse(self.s.writes)

    def test_fire_does_not_hide_overload(self):
        self.arm()
        self.g[101] = 12
        self.b.axis["AAInPort[1]"] = -160
        self.tick(0)
        self.assertEqual(self.g[195], 1)
        self.assertFalse(self.s.writes)

    def test_absolute_position_guard(self):
        self.arm()
        self.tick(6)
        self.assertEqual((self.g[102],self.g[203]), (4,92))

    def test_ten_points(self):
        self.run_points(10)
        rows = self.rows(self.events)
        self.assertEqual([r["status"] for r in rows], ["ok"]*10)
        self.assertEqual({int(r["seq"]) for r in self.rows(self.trace)},set(range(1,11)))

    def test_snapshot_and_trace_survive_failure(self):
        self.b.voltage = lambda: -50 if self.b.axis["APos"] < -220 else -160
        with self.assertRaises(RuntimeError):
            self.run_points(10)
        r, = self.rows(self.events)
        self.assertEqual([r[k] for k in ("fault_state","fault_code","fault_drop_mv",
                          "fault_seq","stop_confirmed")], ["1","1","110","1","True"])
        self.assertTrue(self.rows(self.trace))
        self.assertEqual(self.b.commands.count("ABegin"), 1)

    def test_no_fire_on_persistent_spread(self):
        step = self.b.step
        def jitter():
            if self.g[102] == 5 and self.b.axis["AMotionStat"]:
                self.b.ticks += 1
                self.tick(4 if self.b.ticks % 2 else -2)
            else:
                step()
        self.b.step = jitter
        with self.assertRaises(TimeoutError):
            self.run_points()
        self.assertNotIn("AGenData[101]=12", self.b.commands)
        self.assertIn("AStop", self.b.commands)
        self.assertEqual(self.rows(self.events)[0]["fault_state"], "5")

    def test_old_task(self):
        self.b = VirtualBench()
        with self.assertRaisesRegex(RuntimeError, '7104'):
            self.run_points()
        self.assertFalse(self.b.commands)
