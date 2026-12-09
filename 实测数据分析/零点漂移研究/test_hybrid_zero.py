import unittest
from hybrid_zero import HybridZero, ProbeState


def tracker():
    x = HybridZero(5, 1, 10, .5, .05, 1, 10, 2)
    x.initialize([0], 0, ProbeState.CLEAR)
    return x


class HybridTests(unittest.TestCase):
    def test_frozen_signal_does_not_affect_estimate(self):
        a, b = tracker(), tracker()
        for t in range(1, 12):
            a.update(t, t * .1, ProbeState.CLEAR)
            b.update(t, t * .1, ProbeState.CLEAR)
        self.assertTrue(a.trusted)
        ra = a.update(15, -200, ProbeState.CONTACT)
        rb = b.update(15, 500, ProbeState.CONTACT)
        self.assertEqual(ra.zero_mv, rb.zero_mv)
        self.assertAlmostEqual(ra.rate_mv_s, .1)

    def test_horizon_and_resume_continuity(self):
        x = tracker()
        for t in range(1, 12):
            x.update(t, t * .1, ProbeState.CLEAR)
        frozen = x.update(40, -200, ProbeState.CONTACT)
        self.assertTrue(frozen.limited)
        resumed = x.update(41, 30, ProbeState.CLEAR)
        self.assertAlmostEqual(resumed.zero_mv, frozen.zero_mv)
        self.assertFalse(resumed.rate_trusted)
        self.assertEqual(resumed.rate_mv_s, 0)

    def test_unstable_and_gap_reset(self):
        x = tracker()
        for t in range(1, 12):
            x.update(t, 0 if t < 6 else 10, ProbeState.CLEAR)
        self.assertFalse(x.trusted)
        x.update(20, 0, ProbeState.CLEAR)
        self.assertEqual(len(x.window), 1)
        self.assertFalse(x.trusted)

    def test_offset_limit_and_time_rejection(self):
        x = tracker()
        for t in range(1, 12):
            x.update(t, t * .5, ProbeState.CLEAR)
        result = x.update(21, -10, ProbeState.CONTACT)
        self.assertAlmostEqual(result.zero_mv - x.anchor, 2)
        self.assertTrue(result.limited)
        with self.assertRaises(ValueError):
            x.update(20, 0, ProbeState.CONTACT)

    def test_untrusted_freezes(self):
        x = tracker()
        before = x.update(1, 1, ProbeState.CLEAR)
        after = x.update(5, 100, ProbeState.CONTACT)
        self.assertFalse(after.rate_trusted)
        self.assertEqual(after.zero_mv, before.zero_mv)


if __name__ == "__main__":
    unittest.main()
