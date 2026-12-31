"""Защита малой группы при известном ценовом пороге"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r137.results.sol_4.report import section
from r137.results.sol_4.run import GROUPS, SHIFT, summarize


class PublicationTest(unittest.TestCase):
    def test_known_thresholds_do_not_reveal_one_outlying_package(self):
        point = {
            "buys": 0.05, "linked_sales": 0.02, "forced_sales": 0.01, "sales": 0.03,
            "traded": True, "exact_pass": True, "tolerance_only": False,
            "roundoff_disagreement": False, "threshold_at_design": True,
            "ahead_of_design": False, "binding": ("total_weight",),
            "cash_limit": 1.0, "total_limit": SHIFT, "issue_limit": 1.0, "joint_limit": SHIFT,
        }
        outlier = point | {
            "cash_limit": 0.02, "total_limit": 2 * SHIFT, "issue_limit": 0.2, "joint_limit": 2 * SHIFT,
            "threshold_at_design": False, "ahead_of_design": True,
        }
        # Среднее пяти известных значений и одного иного раскрывает шестое
        dates = [(True, dict.fromkeys(GROUPS, sample)) for sample in ([point] * 5 + [outlier])]
        result = summarize(dates, [], [])
        for row in result["strict"]:
            self.assertFalse(any("limit_bp_of_price" in key for key in row))
            self.assertEqual(row["active_design_boundary"], 5)
            self.assertEqual(row["active_headroom_above_design_tolerance"], 1)
            self.assertEqual(row["mean_buys_pct_of_capital"], 5.0)
        self.assertNotIn("Средний порог", section(result))


if __name__ == "__main__":
    unittest.main()
