from fractions import Fraction
from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r209 import feed as f


class TestInputs(unittest.TestCase):
    def test_tick(self):
        g = f.load()["groups"]["2020-01-02/CUSIP.025537101/BUY"]
        self.assertEqual(f.ticks(g, 1), 0)
        self.assertEqual(f.ticks(g, Fraction(10000, 9346)), 1)
        self.assertEqual(f.ticks(g, 10), 9)
        self.assertEqual(f.ticks(g, 1000), 577)
        self.assertEqual(f.unit(g) * g["qty"]["B"] * f.ticks(g, 10), 9452835)

    def test_settlement(self):
        g = f.load()["groups"]["2020-02-03/CUSIP.025537101/SELL"]
        self.assertEqual(f.due(g), "2020-02-06")
        self.assertEqual(f.unit(g), 9997)

    def test_pair(self):
        by_id = {c["id"]: c for c in f.cases()}
        self.assertEqual(len(by_id), 9)
        self.assertEqual(by_id["B-H/ALL"]["delta"], 3833103344)
        self.assertEqual(by_id["B-H/PLAN_CLOSE_3"]["delta"], 291341577)
        self.assertEqual(by_id["B-M/PLAN_CLOSE_3"]["direction"], -1)
        c = by_id["B-H/ALL"]
        self.assertTrue(any(f.coefficient(c, g) == 0 for g in c["groups"].values()))


if __name__ == "__main__":
    unittest.main()
