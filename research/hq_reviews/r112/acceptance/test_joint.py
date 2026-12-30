import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "joint", Path(__file__).with_name("joint.py")
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Joint(unittest.TestCase):
    def test_one_unknown_two_partners(self):
        p, q, bits = [3600, 0, 1800], [0, 3600, 1800], [None, 1, 1]
        answer = m.brier.bounds(p, q, bits)
        self.assertEqual(answer, m.contrasts(p, q, bits)[0])
        self.assertEqual(answer[:2], (0, 0))
        self.assertEqual(answer[2:], ([0, 1, 1], [0, 1, 1]))

    def test_unknown_not_full(self):
        p, q, bits = [1800], [0], [0, None]
        ans, n, delta = m.contrasts(p, q, bits)
        self.assertEqual((n, delta), (0, 0))
        self.assertEqual(ans[:2], (1800**2, 1800**2))
        self.assertEqual(m.calibration.counts(bits), (1, 0, 0, 0, 0, 0))

    def test_shared_missing(self):
        self.assertEqual(m.calibration.counts([None, 1, 1, None]), (2, 2, 1, 1, 1, 6))
        self.assertEqual(
            m.dispersion.score([0.75, 0.5, 0.25], [0.25, None, 0.5]),
            (1, 0.0625, 0.5, 0.25),
        )
        self.assertEqual(
            m.coverage.combine("STATUS", None, []), (False, "NO_LAYER", 0, 0, 0)
        )

    def test_prediction_with_no_outcomes(self):
        x = m.isolated((426, "FIRST", 6, 0, 7))
        self.assertIsNone(x["after"]["value_j"])
        self.assertEqual(x["after"]["bit_i"], 0)
        self.assertNotIn("result", x["before"])
        self.assertEqual(x["before"]["prob"]["IND"], 0.01)

    def test_scale_and_sign(self):
        answer = m.contrasts([900], [3600], [1, 1])
        self.assertEqual(answer[1:], (1, 2700**2))
        self.assertEqual(answer[0][0] / m.D**2, 0.5625)
