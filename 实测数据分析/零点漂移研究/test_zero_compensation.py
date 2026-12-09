import math
import unittest
from zero_compensation import ProbeState, ZeroCompensator


class ZeroCompensationTests(unittest.TestCase):
    def test_initialization_and_sign(self):
        z = ZeroCompensator(5, 1)
        self.assertEqual(z.initialize([10, 12, 11], 5, ProbeState.CLEAR), 11)
        result = z.update(6, 8, ProbeState.CONTACT)
        self.assertEqual((result.signal_mv, result.drop_mv, result.zero_mv), (-3, 3, 11))

    def test_limit_freeze_and_resume(self):
        z = ZeroCompensator(5, 1)
        z.initialize([0], 0, ProbeState.CLEAR)
        self.assertAlmostEqual(z.update(1, 100, ProbeState.CLEAR).zero_mv, 1)
        for index, state in enumerate((ProbeState.APPROACH, ProbeState.CONTACT_CONFIRM,
                                       ProbeState.CONTACT, ProbeState.SEPARATION_CONFIRM,
                                       ProbeState.UNKNOWN), start=2):
            self.assertEqual(z.update(index, -100, state).zero_mv, 1)
        self.assertAlmostEqual(z.update(7, -100, ProbeState.CLEAR).zero_mv, 0)

    def test_reject_invalid_without_advancing(self):
        z = ZeroCompensator(5, 1)
        with self.assertRaises(ValueError):
            z.initialize([0], 0, ProbeState.CONTACT)
        z.initialize([0], 1, ProbeState.CLEAR)
        for t, signal, state in ((0, 1, ProbeState.CLEAR),
                                 (2, math.nan, ProbeState.CLEAR), (2, 1, "clear")):
            with self.assertRaises(ValueError):
                z.update(t, signal, state)
        self.assertEqual(z.previous_time_s, 1)
        self.assertEqual(z.zero_mv, 0)

    def test_identical_time_has_no_update(self):
        z = ZeroCompensator(5, 1)
        z.initialize([2], 1, ProbeState.CLEAR)
        self.assertEqual(z.update(1, 10, ProbeState.CLEAR).zero_mv, 2)


if __name__ == "__main__":
    unittest.main()
