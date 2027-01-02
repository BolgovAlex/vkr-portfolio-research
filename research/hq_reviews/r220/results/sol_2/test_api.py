import unittest
from decimal import Decimal, localcontext
from fractions import Fraction

from api import _bridge, _bridge_pair, account, feed, study


class AccountTest(unittest.TestCase):
    def test_account_points_and_waiting_scope(self):
        strict, flat = feed.cases()
        reference = feed.reference()
        s = account(strict, reference)
        f = account(flat, reference)
        self.assertEqual((s["status"], f["status"]), ("OK", "OK"))
        self.assertEqual(s["books"]["H"]["months_below"], 198)
        self.assertEqual(s["books"]["H"]["max_recovery"], 91)
        self.assertEqual(f["books"]["H"]["months_below"], "UNKNOWN")
        self.assertEqual(f["books"]["H"]["max_recovery"], "UNKNOWN")
        self.assertEqual(len(f["books"]["H"]["points"]), 26)
        self.assertEqual(Decimal(f["books"]["H"]["points"][0]["index_100"]), 100)
        self.assertNotIn(strict["end"], [p["date"] for p in f["books"]["H"]["points"]])

    def test_bridge_main_result(self):
        result = study()
        self.assertEqual(set(result), {"cases", "bridge", "summary", "panel"})
        self.assertEqual(set(result["bridge"]["pairs"]), set(feed.PAIRS))
        bm = result["bridge"]["pairs"]["B-M"]
        self.assertEqual(bm["total_sign"], -1)
        self.assertEqual(bm["without_2020_sign"], -1)
        self.assertTrue(Decimal("2.617") < Decimal(bm["fraction_2020_pct"]) < Decimal("2.618"))
        self.assertGreater(Decimal(bm["required_2020_pct"]), Decimal(bm["fraction_2020_pct"]))
        self.assertFalse(bm["growth_target_met"])

    def test_log_bridge_exact_target_and_zero_without_year(self):
        left = tuple(map(Fraction, (100, 120, 120, 132, 110)))
        right = (Fraction(100),) * 5
        with localcontext() as ctx:
            ctx.prec = 60
            row = _bridge_pair(left, right, Fraction(11, 10))
            parts = (row["strict_log_bp"], row["late_2019_log_bp"], row["log_2020_bp"], row["log_2021_bp"])
            self.assertLess(abs(sum(map(Decimal, parts)) - Decimal(row["total_log_bp"])), Decimal("1e-50"))
        self.assertEqual(row["without_2020_sign"], 0)
        self.assertEqual(Decimal(row["fraction_2020_pct"]), 10)
        self.assertEqual(Decimal(row["required_2020_pct"]), 10)
        self.assertEqual(Decimal(row["gap_2020_pp"]), 0)
        self.assertTrue(row["growth_target_met"])

    def test_required_2020_effect_can_be_negative(self):
        left = tuple(map(Fraction, (100, 150, 150, 135, 135)))
        right = (Fraction(100),) * 5
        row = _bridge_pair(left, right, Fraction(6, 5))
        self.assertEqual(Decimal(row["required_2020_pct"]), -20)
        self.assertEqual(Decimal(row["fraction_2020_pct"]), -10)
        self.assertEqual(Decimal(row["gap_2020_pp"]), 10)
        self.assertTrue(row["growth_target_met"])

    def test_gap_in_one_book_preserves_other_comparisons(self):
        strict, flat = feed.cases()
        reference = feed.reference()
        flat["books"]["B"]["points"] = [
            point for point in flat["books"]["B"]["points"] if point["date"] != "2020-12-31"
        ]
        bridge = _bridge(account(strict, reference), account(flat, reference))
        self.assertEqual(bridge["pairs"]["B-M"]["status"], "UNKNOWN")
        self.assertEqual(bridge["pairs"]["H-M"]["status"], "OK")

    def test_mismatched_prefix_stops_only_dependent_pairs(self):
        strict, flat = feed.cases()
        reference = feed.reference()
        point = flat["books"]["B"]["points"][1]
        point["nav_usd"] = str(Decimal(point["nav_usd"]) + 1)
        bridge = _bridge(account(strict, reference), account(flat, reference))
        self.assertEqual(bridge["pairs"]["B-M"]["status"], "STOP")
        self.assertEqual(bridge["pairs"]["H-M"]["status"], "OK")


if __name__ == "__main__":
    unittest.main()
