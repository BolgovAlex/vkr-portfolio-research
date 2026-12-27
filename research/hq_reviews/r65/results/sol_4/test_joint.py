"""Авторские проверки явных сертификатов и достижимости совместного стресса"""

import unittest
from fractions import Fraction

from joint import inverse_capped_sum, joint_stress


def group(limit, **rates):
    return {"limit_bps": Fraction(limit), "cost_by_model": rates, "close_cents": 10_000, "orders": []}


def check(slack, rates, model="B"):
    return {"id": f"{model}/2020-02-28/submit", "model": model, "signal": "2020-02-28",
            "date": "2020-02-28", "phase": "submit", "slack_micro": slack, "rates": rates}


class JointStressTest(unittest.TestCase):
    def pair(self, groups, checks, gap):
        result = joint_stress(groups, checks, {"B": 1000 + gap, "M": 1000, "H": 1000})
        return result["summary"]["B-M"], result["rows"]

    def test_inverse_hits_fractional_and_exact_knots(self):
        caps = {"a": Fraction(2), "b": Fraction(5, 2)}
        slopes = {"a": Fraction(2), "b": Fraction(1)}
        self.assertEqual(inverse_capped_sum(caps, slopes, 0, 6), 2)
        self.assertEqual(inverse_capped_sum(caps, slopes, 0, Fraction(25, 4)), Fraction(9, 4))
        self.assertEqual(inverse_capped_sum(caps, slopes, 0, Fraction(13, 2)), Fraction(5, 2))
        self.assertIsNone(inverse_capped_sum(caps, slopes, 0, 7))

    def test_exact_touch_and_first_whole_cross(self):
        groups = {"a": group(2, B=2), "b": group(10, B=3), "unhelpful": group(20, M=5)}
        bound, rows = self.pair(groups, [check(100, {"a": 2, "b": 3})], 10)
        self.assertEqual(bound["joint_status"], "CROSS")
        self.assertEqual(bound["exact_touch_bp"], 2)
        self.assertEqual(bound["strict_cross_infimum_bp"], 2)
        self.assertEqual(bound["first_integer_cross_bp"], 3)
        self.assertEqual(bound["first_whole_bp_each_cross_bp"], 3)
        witnesses = [row for row in rows["joint_witnesses.csv"] if row["pair"] == "B-M"]
        self.assertNotIn("unhelpful", {row["key"] for row in witnesses})
        self.assertEqual({row["pair_gap_micro"] for row in witnesses if row["scenario"] == "TOUCH"}, {0})
        self.assertTrue(all(row["pair_gap_micro"] < 0 for row in witnesses if row["scenario"] == "CROSS"))

    def test_negative_gap_shared_key_and_separate_budgets(self):
        groups = {"x": group(4, H=2, M=5), "y": group(4, M=1)}
        budgets = [check(7, {"x": 2}, model="H"), check(25, {"x": 5, "y": 1}, model="M")]
        result = joint_stress(groups, budgets, {"B": 1000, "H": 1000, "M": 1010})
        bound = result["summary"]["H-M"]
        self.assertEqual(bound["joint_status"], "CROSS")
        self.assertEqual(bound["initial_gap_micro"], -10)
        self.assertEqual(bound["exact_touch_bp"], "5/2")
        self.assertEqual(bound["first_whole_bp_each_cross_bp"], 3)
        rows = [row for row in result["rows"]["joint_cash.csv"]
                if row["pair"] == "H-M" and row["scenario"] == "WHOLE_BP_CROSS"]
        self.assertEqual({row["model"]: row["stressed_slack_micro"] for row in rows}, {"H": 1, "M": 7})
        cross = [row for row in result["rows"]["joint_witnesses.csv"]
                 if row["pair"] == "H-M" and row["scenario"] == "WHOLE_BP_CROSS"]
        self.assertEqual({row["pair_gap_micro"] for row in cross}, {2})

    def test_cash_certificate_can_exclude_joint_tie_when_local_caps_cannot(self):
        groups = {"a": group(10, B=1), "b": group(10, B=1)}
        budgets = [check(10, {"a": 1, "b": 1})]
        bound, rows = self.pair(groups, budgets, 12)
        self.assertEqual(bound["joint_status"], "NO")
        self.assertEqual(bound["box_max_gain_micro"], 20)
        self.assertEqual(bound["max_gain_bound_micro"], 10)
        self.assertEqual(bound["remaining_gap_bound_micro"], 2)
        self.assertEqual(bound["certificate_check"], budgets[0]["id"])
        self.assertFalse(any(row["pair"] == "B-M" for row in rows["joint_witnesses.csv"]))

    def test_touch_without_strict_cross(self):
        groups = {"a": group(10, B=1), "b": group(10, B=1)}
        bound, rows = self.pair(groups, [check(10, {"a": 1, "b": 1})], 10)
        self.assertEqual(bound["joint_status"], "TOUCH")
        self.assertEqual(bound["exact_touch_bp"], 5)
        self.assertIsNone(bound["strict_cross_infimum_bp"])
        cash, = [row for row in rows["joint_cash.csv"] if row["pair"] == "B-M"]
        self.assertEqual(cash["stressed_slack_micro"], 0)

    def test_cash_bound_and_witness_can_certify_a_nonzero_interval(self):
        groups = {"a": group(6, B=20, H=10), "b": group(4, B=10, H=10)}
        bound, rows = self.pair(groups, [check(60, {"a": 10, "b": 10}, model="H")], 95)
        self.assertEqual(bound["joint_status"], "CROSS")
        self.assertEqual(bound["lower_bound_bp"], "7/2")
        self.assertEqual(bound["touch_upper_bound_bp"], "57/16")
        self.assertIsNone(bound["exact_touch_bp"])
        self.assertEqual(bound["first_integer_cross_bp"], 4)
        self.assertIsNone(bound["first_whole_bp_each_cross_bp"])
        self.assertTrue(all(Fraction(row["stressed_slack_micro"]) >= 0 for row in rows["joint_cash.csv"]))

    def test_unknown_when_bound_does_not_exclude_a_tie_and_no_witness(self):
        groups = {"a": group(4, B=10), "b": group(10, B=10, M=9)}
        bound, _ = self.pair(groups, [check(100, {"a": 10, "b": 10})], 48)
        self.assertEqual(bound["joint_status"], "UNKNOWN")
        self.assertEqual(bound["max_gain_bound_micro"], 50)
        self.assertIsNone(bound["touch_upper_bound_bp"])


if __name__ == "__main__":
    unittest.main()
