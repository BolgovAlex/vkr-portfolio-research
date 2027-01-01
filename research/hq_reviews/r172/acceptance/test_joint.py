from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from r172.results.sol_2 import app


class Check(unittest.TestCase):
    def test_equal_cash(self):
        capital, names, prices, p = app.plan_from(app.SAMPLE)
        self.assertEqual(p["cash"] * capital, app.Q("89189.2"))
        self.assertEqual(sum(p["v"][0]), sum(p["v"][1]))
        with self.assertRaises(app.MissingOutcome):
            app.mark(prices, names, p, {})

    def test_limit(self):
        d = joint.feed.DELTA
        self.assertEqual(joint.decision(0, -d, d), "UNCERTAIN")
        self.assertEqual(joint.decision(0, -d / 2, d / 2), "EQUIVALENT")
        self.assertEqual(joint.decision(d, 0, 2 * d), "UNCERTAIN")
        self.assertEqual(joint.decision(d, d / 2, 2 * d), "FIRST")


if __name__ == "__main__":
    unittest.main()
