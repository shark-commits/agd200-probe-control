"""7105 only. No network imports or hardware sessions."""
import csv
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from tap_demo import DEMO, SOURCE, VirtualBench
from tap_sim import TapSim
from probe_tap_7105 import run_taps, FIRE, drift


def bench():
    b = VirtualBench()
    b.sim = TapSim(SOURCE.with_name("probe_tap_7105.pup2"))
    b.sim.axis = b.axis
    b.voltage = lambda: -50 - 4 * max(0, b.axis["APos"] + 220)
    return b


class Test7105(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "event.csv"
        self.trace = self.out.with_name("trace.csv")
        self.b = bench()
        self.g = self.b.sim.g

    def run_group(self, n=1):
        run_taps(self.b, replace(DEMO, count=n), self.out, clock=self.b, trace_path=self.trace)

    def read(self, path=None):
        with (path or self.out).open(encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def arm(self):
        g = self.g
        g[110:120] = [-300, 140, -100, -50, 12, 90, 6, 200, 500, 1]
        g[141:143] = [20, -500]
        g[163:166] = [30, 100000, 100000]
        self.b.axis["APTPKeepMoving"] = 1
        g[101], g[103] = 11, 1
        self.b.sim.tick()
        self.b.axis["AMotionStat"] = 33

    def sample(self, z):
        self.b.axis["APosErr"] = -z
        self.b.sim.tick()

    def test_ten_same_point(self):
        self.run_group(10)
        a = self.read()
        self.assertEqual(len(a), 10)
        for i,r in enumerate(a, 1):
            self.assertEqual((int(r["point"]), r["status"], r["stop_confirmed"]), (i, "ok", "True"))
            self.assertEqual((r["revision"],r["device_revision"]), ("7105", "7105"))
            self.assertEqual(int(r["confirm_loop"])-int(r["first_loop"]),3)
            self.assertEqual(len(json.loads(r["arm_window"])),8)
            self.assertEqual(len(json.loads(r["stop_samples"])),11)
            self.assertEqual(list(map(len,json.loads(r["clear_samples"]))),[9,9])
            self.assertEqual(int(r["upl_fire_streak"]),3)
            self.assertEqual(int(r["return_pos"]),DEMO.start)
            if i > 1:
                self.assertGreaterEqual(float(r["point_start_s"]),float(a[i-2]["finished_s"]))
        self.assertEqual(self.b.commands.count(FIRE),10)
        self.assertEqual({int(r["point"]) for r in self.read(self.trace)},set(range(1,11)))

    def test_7104_rejected(self):
        self.g[100] = 7104
        with self.assertRaisesRegex(RuntimeError,"7104"):
            self.run_group()
        self.assertFalse(self.b.commands)
        self.assertEqual(self.read()[0]["device_revision"],"7104")

    def test_no_auto_move(self):
        self.b.axis["APos"] += 10
        with self.assertRaisesRegex(RuntimeError,"起点"):
            self.run_group()
        self.assertFalse(self.b.commands)

    def test_qualify_then_drop_on_fire(self):
        self.arm()
        for _ in range(10):
            self.sample(-3)
        self.assertEqual(self.g[173],3)
        self.g[101] = 12
        self.sample(2)
        self.assertEqual(self.g[175:179],[-303,-298,0,1])
        self.assertEqual(self.g[201:204],[33,0,96])
        self.assertEqual(self.g[107],9)
        for _ in range(16):
            self.sample(0)
            self.assertFalse(self.b.sim.writes)
            self.assertEqual(self.g[102],4)

    def test_ordered_slow_motion(self):
        self.arm()
        for z in [0,0,1,1,2,2,3,4]:
            self.sample(z)
        self.assertEqual(self.g[171],0)
        self.assertTrue(drift([1,1,0,0,-1,-3]))
        self.assertFalse(drift([1,-1,1,-2]))
        self.assertFalse(drift([0,0,1,1,2,2,3,3]))

    def test_no_fire_before_three_windows(self):
        self.arm()
        for _ in range(8):
            self.sample(0)
        self.assertEqual(self.g[173],1)
        self.g[101] = 12
        self.sample(0)
        self.assertEqual(self.g[203],96)
        self.assertFalse(self.b.sim.writes)

    def test_transient_stale_before_send(self):
        rd = self.b.rd
        calls = []
        def read(key):
            if key == 'AGenData[173]' and self.g[173] == 3:
                calls.append(key)
                if len(calls) == 2:
                    return "0"
            return rd(key)
        self.b.rd = read
        self.run_group()
        self.assertEqual(self.read()[0]["host_rechecks"],"1")
        self.assertEqual(self.b.commands.count(FIRE),1)

    def test_lost_window_never_send(self):
        rd = self.b.rd
        calls = []
        def read(key):
            if key == 'AGenData[173]' and self.g[173] == 3:
                calls.append(key)
                if len(calls) > 1:
                    return "0"
            return rd(key)
        self.b.rd = read
        with self.assertRaises(TimeoutError):
            self.run_group()
        self.assertNotIn(FIRE,self.b.commands)
        self.assertIn("AStop", self.b.commands)
        self.assertEqual(self.read()[0]["fire_s"],"")

    def test_unknown_fire_delivery(self):
        wr = self.b.wr
        def write(cmd):
            result = wr(cmd)
            if cmd == FIRE:
                raise ConnectionError("missing response")
            return result
        self.b.wr = write
        with self.assertRaises(ConnectionError):
            self.run_group(10)
        self.assertEqual(self.b.commands.count(FIRE),1)
        self.assertIn("AStop",self.b.commands)
        self.assertEqual(self.read()[0]["status"],"invalid")

    def test_stop_rejection_keeps_all_samples(self):
        rd = self.b.rd
        positions = iter([-300,-309,-297]+[-300]*8)
        def read(key):
            if key == "APos" and "AStop" in self.b.commands:
                return str(next(positions))
            return rd(key)
        self.b.rd = read
        with self.assertRaisesRegex(RuntimeError,"停机"):
            self.run_group(10)
        r, = self.read()
        self.assertEqual((r["stop_confirmed"],r["stop_range"]),("False","12"))
        self.assertEqual(len(json.loads(r["stop_samples"])),11)
        self.assertNotIn("AGenData[101]=13", self.b.commands)

    def test_fixed_group_reference(self):
        self.b.voltage = lambda: -50 + min(8, 4*self.b.commands.count("AGenData[101]=13")) - 4*max(0,self.b.axis["APos"]+220)
        rd = self.b.rd
        def read(key):
            return str(self.b.voltage()) if key=="AAInPort[1]" else rd(key)
        self.b.rd = read
        with self.assertRaisesRegex(RuntimeError,"整组"):
            self.run_group(10)
        self.assertEqual(self.b.commands.count(FIRE),2)

    def test_air_miss(self):
        self.b.voltage = lambda: -50
        with self.assertRaisesRegex(RuntimeError,"故障 2"):
            self.run_group(10)
        r, = self.read()
        self.assertEqual((r["fault_code"],r["stop_confirmed"]),("2","True"))
        self.assertEqual(self.b.commands.count(FIRE),1)

    def test_overload(self):
        self.b.voltage = lambda:-160 if self.b.axis["APos"]>-240 else -50
        with self.assertRaisesRegex(RuntimeError,"故障 1"):
            self.run_group(10)
        self.assertEqual(self.read()[0]["fault_code"],"1")
        self.assertNotIn("AGenData[101]=13",self.b.commands)


    def test_failure_persisted_without_next_point(self):
        from tap_batch_7105 import record_group
        wr = self.b.wr
        self.b.wr = lambda cmd: "ERR 21" if cmd == "AStop" else wr(cmd)
        with self.assertRaisesRegex(RuntimeError,"停机"):
            record_group(self.b,replace(DEMO,count=10),clock=self.b,directory=self.out.parent)
        folder, = self.out.parent.glob("synthetic7105_*")
        summary = json.loads((folder/"summary.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["status"],summary["attempted"],summary["valid"]),("aborted",1,0))
        self.assertEqual(summary["invalid"][0]["stop_confirmed"],"False")
        self.assertNotIn("AGenData[101]=13",self.b.commands)
        self.assertTrue(self.read(folder/"trace.csv"))

    def test_heartbeat_lost_in_approach(self):
        self.arm()
        for _ in range(10):
            self.sample(0)
        self.g[101] = 12
        self.sample(0)
        self.assertEqual(self.g[102],1)
        self.b.axis["APosRef"] = -245
        for _ in range(85):
            self.sample(0)
        self.assertEqual(self.g[107],6)
        self.assertEqual(self.b.axis["AAbsTrgt"],-245)

    def test_drive_failure_beats_qualification(self):
        self.arm()
        for _ in range(10):
            self.sample(0)
        self.b.axis["AMotionStat"] = 9
        self.g[101] = 12
        self.sample(0)
        self.assertEqual(self.g[107],8)
        self.assertFalse(self.b.sim.writes)

    def test_unreleased_never_ack(self):
        rd = self.b.rd
        def read(key):
            if key=="AAInPort[1]" and "AStop" in self.b.commands:
                return "-70"
            return rd(key)
        self.b.rd = read
        with self.assertRaisesRegex(RuntimeError,"未恢复"):
            self.run_group(10)
        self.assertEqual(self.b.commands.count(FIRE),1)
        self.assertNotIn("AGenData[101]=13",self.b.commands)

    def test_96_realistic_last_cycle_keeps_evidence(self):
        wr = self.b.wr
        def write(cmd):
            result = wr(cmd)
            if cmd == FIRE:
                self.b.axis["APosErr"] = -5
                self.b.sim.tick()
            return result
        self.b.wr = write
        with self.assertRaisesRegex(RuntimeError,"故障 9"):
            self.run_group(10)
        r, = self.read()
        self.assertEqual(r["fault_detail"],"96")
        self.assertEqual(r["upl_fire_streak"],"0")
        self.assertEqual(json.loads(r["arm_window"]),[-300]*7+[-295])
        self.assertEqual(self.b.commands.count(FIRE),1)
