import math
import unittest
from spike_filter import SpikeFilter


class SpikeFilterTests(unittest.TestCase):
    def test_initialization(self):
        f = SpikeFilter(25)
        self.assertEqual(f.initialize(-100), -100)
        with self.assertRaises(ValueError):
            f.initialize(math.nan)

    def test_isolated_spike_is_dropped(self):
        f = SpikeFilter(25)
        f.initialize(-100)
        a = f.update(-100)          # normal
        b = f.update(-180)          # single spike, jump 80
        c = f.update(-101)          # back to normal
        self.assertFalse(a.spike_flag)
        self.assertTrue(b.spike_flag)
        self.assertTrue(b.spike_dropped)
        self.assertEqual(b.input_ctrl, -100)   # held previous valid
        self.assertEqual(c.input_ctrl, -101)   # resumed
        self.assertEqual(f.valid, -101)
        self.assertEqual(f.event_count, 0)

    def test_two_consecutive_jumps_accepted(self):
        f = SpikeFilter(25)
        f.initialize(-100)
        f.update(-160)              # streak 1, dropped
        b = f.update(-160)          # streak 2, accepted
        self.assertEqual(b.input_ctrl, -160)
        self.assertFalse(b.spike_dropped)
        self.assertEqual(b.streak, 2)
        self.assertEqual(f.event_count, 0)

    def test_three_consecutive_jumps_record_event(self):
        f = SpikeFilter(25)
        f.initialize(-100)
        f.update(-160)
        f.update(-160)
        c = f.update(-160)          # streak 3 -> event
        self.assertEqual(c.streak, 3)
        self.assertEqual(c.event_count, 1)
        self.assertEqual(f.event_count, 1)

    def test_threshold_boundary_and_no_state_advance_on_error(self):
        f = SpikeFilter(25)
        f.initialize(-100)
        a = f.update(-75)           # exactly 25 -> normal
        self.assertEqual(a.input_ctrl, -75)
        self.assertFalse(a.spike_flag)
        with self.assertRaises(ValueError):
            f.update(math.nan)
        self.assertEqual(f.valid, -75)
        self.assertEqual(f.streak, 0)

    def test_slow_ramp_passes(self):
        f = SpikeFilter(25)
        f.initialize(-100)
        vals = [-100 + 3 * i for i in range(1, 11)]   # 3 mV/step ramp
        out = [f.update(v) for v in vals]
        self.assertTrue(all(not x.spike_flag for x in out))
        self.assertEqual(out[-1].input_ctrl, vals[-1])


if __name__ == "__main__":
    unittest.main()
