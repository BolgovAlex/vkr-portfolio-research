"""Существенные границы объединенной ведомости R186."""

from pathlib import Path
import sys
import unittest
from fractions import Fraction as Q

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = joint.feed.cases()

    def case(self, order, ms):
        (group,) = joint.clusters(
            [row for row in self.rows if row["order_id"] == order]
        )
        return next(r for r in group if r["delay_ms"] == ms)

    def test_change_of_mark(self):
        r = self.case("AMZN-36000-BUY-100-0", 1000)
        self.assertEqual(Q(r["nav_change_usd"]), Q("-10.7215"))
        self.assertEqual(r["total_usd"], Q("-14.2785"))
        self.assertLess(Q(r["t_bp"]), 0)
        self.assertGreater(Q(r["a_bp"]), 0)

    def test_known_and_rejected(self):
        r = self.case("AMZN-36000-SELL-100-10", 1000)
        self.assertEqual(r["miss_exact_cause"], "BEFORE_FEE")
        self.assertTrue(r["miss_certain"])
        r = self.case("AMZN-36000-SELL-100-0", 1000)
        self.assertIsNone(r["t_bp"])
        self.assertIsNone(r["miss_possible"])
        self.assertEqual(r["total_usd"], 0)

    def test_visible_is_not_final(self):
        r = self.case("AMZN-37800-SELL-10000-10", 1000)
        self.assertEqual((r["q_lo"], r["q_hi"]), (944, 10000))
        self.assertTrue(Q(r["a_bp"]) <= 10 < Q(r["t_bp"]))
        self.assertTrue(r["total_certain"])
        self.assertFalse(r["miss_certain"])
        self.assertTrue(r["miss_possible"])
        self.assertIsNone(r["miss_exact_cause"])
        s = joint.summarize("visible", [r])
        self.assertIsNone(s["missed_fraction"])
        self.assertEqual((s["miss_certain"], s["miss_possible"]), (0, 1))

    def test_alternatives(self):
        result = joint.lookup(self.rows, "AMZN-36000-SELL-100-0")
        self.assertEqual(result.count("AMZN-36000-SELL-100-0-"), 3)
        self.assertIn("Отказ", result)
        with self.assertRaises(ValueError):
            joint.lookup(self.rows, "AMZN")


if __name__ == "__main__":
    unittest.main()
