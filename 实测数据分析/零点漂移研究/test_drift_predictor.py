import math
import unittest
from drift_predictor import DriftPredictor, ProbeState


class DriftPredictorTests(unittest.TestCase):
    def test_initialization(self):
        p = DriftPredictor(5.0, 1.0)
        # 外推起点取窗口末值，不是中位数
        self.assertEqual(p.initialize([(0.0, -100.0), (1.0, -101.0)], 1.0), -101.0)
        with self.assertRaises(ValueError):
            p.initialize([(0.0, math.nan), (1.0, -100.0)], 1.0)

    def test_frozen_extrapolation_ignores_input(self):
        """非 CLEAR 阶段：输入剧变不得改变零点，只按 k0 外推。"""
        p = DriftPredictor(10.0, 1.0)
        # 构造 10 s 斜率 0.5 mV/s 的悬空窗口：input = -100 - 0.5*t
        samples = [(t, -100.0 - 0.5 * t) for t in range(11)]
        p.initialize(samples, 10.0)
        # 初始化时窗口已够，k0 应为 -0.5，z0 为末值 -105
        self.assertAlmostEqual(p.k0, -0.5, places=6)
        self.assertAlmostEqual(p.z0, -105.0, places=6)
        # 冻结 5 s，输入因接触暴降 200 mV
        r = p.update(15.0, -305.0, ProbeState.CONTACT)
        expected_zero = -105.0 + (-0.5) * 5.0
        self.assertAlmostEqual(r.zero_est_mv, expected_zero, places=6)
        self.assertTrue(r.predicting)
        self.assertAlmostEqual(p.k0, -0.5, places=6)   # 速率未被输入污染
        self.assertAlmostEqual(p.z0, -105.0, places=6)  # 起点未被输入污染

    def test_clear_updates_rate(self):
        p = DriftPredictor(3.0, 1.0)
        p.initialize([(0.0, -100.0), (1.0, -100.0)], 1.0)
        for t in range(2, 6):
            p.update(float(t), -100.0 - 0.4 * t, ProbeState.CLEAR)
        self.assertAlmostEqual(p.k0, -0.4, places=6)

    def test_rate_limit(self):
        p = DriftPredictor(3.0, 0.2)
        p.initialize([(0.0, -100.0), (1.0, -100.0)], 1.0)
        for t in range(2, 6):
            p.update(float(t), -100.0 - 5.0 * t, ProbeState.CLEAR)
        self.assertAlmostEqual(p.k0, -0.2, places=6)

    def test_all_frozen_states(self):
        p = DriftPredictor(10.0, 1.0)
        samples = [(t, -100.0 - 0.5 * t) for t in range(11)]
        p.initialize(samples, 10.0)
        z_before = p.z0
        for st in (ProbeState.APPROACH, ProbeState.CONTACT_CONFIRM,
                   ProbeState.CONTACT, ProbeState.SEPARATION_CONFIRM,
                   ProbeState.UNKNOWN):
            r = p.update(11.0, -500.0, st)
            self.assertTrue(r.predicting)
            self.assertEqual(p.z0, z_before)
        self.assertAlmostEqual(p.k0, -0.5, places=6)

    def test_invalid_input_does_not_advance(self):
        p = DriftPredictor(3.0, 1.0)
        p.initialize([(0.0, -100.0), (1.0, -100.0)], 1.0)
        with self.assertRaises(ValueError):
            p.update(0.5, -100.0, ProbeState.CLEAR)
        with self.assertRaises(ValueError):
            p.update(2.0, math.nan, ProbeState.CLEAR)
        with self.assertRaises(ValueError):
            p.update(2.0, -100.0, "clear")
        self.assertEqual(p.z0, -100.0)

    def test_irregular_window_refreshes_rate(self):
        p = DriftPredictor(3, 1)
        p.initialize([(0, 0), (1, 0)], 1)
        for i in range(1, 80):
            t = 1 + i * 0.11
            p.update(t, -0.4 * t, ProbeState.CLEAR)
        self.assertAlmostEqual(p.k0, -0.4, places=5)

    def test_resume_resets_window_and_requires_fresh_span(self):
        p = DriftPredictor(3, 1)
        p.initialize([(0, 0), (3, 3)], 3)
        p.update(10, -100, ProbeState.CONTACT)
        p.update(30, -100, ProbeState.CONTACT)
        p.update(31, 20, ProbeState.CLEAR)
        self.assertEqual(p.window, [(31, 20)])
        self.assertEqual(p.k0, 0)
        p.update(32, 19.5, ProbeState.CLEAR)
        p.update(34, 18.5, ProbeState.CLEAR)
        self.assertAlmostEqual(p.k0, -0.5)

    def test_frozen_time_cannot_reverse(self):
        p = DriftPredictor(3, 1)
        p.initialize([(0, 0), (3, 3)], 3)
        p.update(20, 1, ProbeState.CONTACT)
        with self.assertRaises(ValueError):
            p.update(10, 1, ProbeState.CONTACT)

    def test_invalid_initialization_is_atomic(self):
        p = DriftPredictor(3, 1)
        p.initialize([(0, 0), (3, 3)], 3)
        for samples, now in (([(5, 1), (6, 2)], 1),
                             ([(2, 1), (1, 2)], 2)):
            with self.assertRaises(ValueError):
                p.initialize(samples, now)
            self.assertEqual((p.z0, p.t0, p.k0), (3, 3, 1))

    def test_shared_probe_state(self):
        from zero_compensation import ProbeState as SharedState
        self.assertIs(ProbeState, SharedState)


if __name__ == "__main__":
    unittest.main()
