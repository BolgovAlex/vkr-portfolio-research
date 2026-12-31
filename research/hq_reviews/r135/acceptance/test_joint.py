import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Integration(unittest.TestCase):
    def test_strict_inequalities(self):
        for hi, mass in ((0, -1), (-1, 0)):
            self.assertEqual(j.decision(hi, mass, 0, 0)["transfer"], "FAIL")
        self.assertEqual(j.decision(-1, -1, 0, 0)["recommend"], "CANDIDATE")
        for a, b in [(0, -0.1), (-0.1, 0)]:
            self.assertEqual(
                j.decision(-1, -1, a, b), dict(transfer="PASS", recommend="REJECT")
            )
        self.assertEqual(j.decision(-1, None, 0, 0)["recommend"], "UNKNOWN")

    def test_ranks_with_ties(self):
        self.assertAlmostEqual(j.rho([1, 1, 3], (5, 5, 0)), -1.0)
        self.assertIsNone(j.rho([1, 1], (2, 1)))
        self.assertIsNone(j.rho([1, 2], (2, None)))

    def test_calendar(self):
        i = j.blocks(7, 3)
        self.assertEqual(i.shape, (10000, 7))
        self.assertTrue(np.all((i[:, 2] - i[:, 0]) % 7 == 2))
        self.assertTrue(np.any(i[:, 0] == 6))
        self.assertIsNone(j.estimate([None] * 7, i))
        a = j.estimate([1, None, 0, None, None, None, None], i)
        self.assertEqual((a["n"], a["mean"]), (2, 0.5))
        self.assertLess(a["draws"], 10000)

    def test_saving_sign(self):
        from unittest.mock import patch

        row = dict(moves={"x": (1, 2, 0.005)})
        with (
            patch.object(j.account, "compare", return_value={"sale_fee": -3e-7}),
            patch.object(j.reserve, "buffer") as f,
        ):
            f.return_value = {"future_saving": 3e-7}
            self.assertEqual(j.cost_check(row), 1)
            for x in (None, -3e-7):
                f.return_value = {"future_saving": x}
                with self.assertRaises(ValueError):
                    j.cost_check(row)


if __name__ == "__main__":
    unittest.main()
