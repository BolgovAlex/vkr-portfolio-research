from pathlib import Path
import sys
import unittest
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class TestScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = joint.assemble()

    def test_calendar(self):
        w = self.t["windows"]
        self.assertEqual(len(w), 289)
        self.assertEqual(sum(r["substitutions"] for r in self.t["summary"]), 17)
        self.assertEqual((w[258]["end"], w[259]["end"]), ("2019-06-28", "2019-07-31"))
        self.assertEqual(sum(r["strict_start"] and not r["strict"] for r in w), 12)
        self.assertEqual(
            [r["window"] for r in w if r["union"] == "INHERITED"], [275, 276]
        )
        self.assertEqual(sum(r["union"] == "DIRECT" for r in w), 28)
        self.assertTrue(all(w[276][b] == "INHERITED" for b in joint.feed.BOOKS))
        self.assertEqual(sum(r["ready_steps"] == 0 for r in w), 52)

    def test_threshold(self):
        self.assertLessEqual(100 * 14, 5 * 289)
        self.assertGreater(100 * 15, 5 * 289)
        for r in self.t["summary"]:
            known = r["above_25"]
            safe = r["safe_to_pass"]
            self.assertEqual(r["max_allowed"], 14)
            self.assertEqual(known + 30 - safe, 14)
            self.assertEqual(known + r["new_to_breach"], 15)
            self.assertEqual((r["var_status"], r["es_status"]), ("UNKNOWN", "UNKNOWN"))
            self.assertEqual(
                r["es_no_new_excess"], "UNKNOWN" if r["book"] == "E" else "PASS"
            )

    def test_relative_capital(self):
        r = next(r for r in self.t["crossover"] if r["pair"] == "H-M")
        self.assertEqual(round(D(r["tie_ratio"]), 8), D("0.97132964"))
        self.assertEqual(round(D(r["relative_buffer_pct"]), 4), D("4.8803"))
        self.assertFalse(any(q["reversed"] for q in self.t["crossover"]))
        self.assertEqual(
            sum(q["turnover_pass"] and q["drawdown_pass"] for q in self.t["limits"]), 2
        )


if __name__ == "__main__":
    unittest.main()
