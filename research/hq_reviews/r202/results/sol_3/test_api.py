from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r202 import feed
from r202.results.sol_3 import api


def zero_fill(d):
    return {
        "shares": 100, "mid2": 1_000, "d": d,
        "side": "BUY" if d == 1 else "SELL",
        "q0": 0, "g0": 0, "lo": 0, "hi": 0, "visible_hi": 0,
        "blocks": [], "cap": 0, "p0": 500,
    }


def different_gross(d):
    return {
        "shares": 2, "mid2": 200_000, "d": d,
        "side": "BUY" if d == 1 else "SELL",
        "q0": 0, "g0": 0, "lo": 1, "hi": 1, "visible_hi": 1,
        "blocks": [[2, 7, 1, 5]], "cap": 3,
        "p0": 100_066 if d == 1 else 99_933,
    }


class ThresholdTests(unittest.TestCase):
    def test_exact_half_cent_and_first_breach_on_both_sides(self):
        for d in (1, -1):
            c = zero_fill(d)
            row = api.threshold(c)
            self.assertEqual(row["sure_through"], "1/2")
            self.assertEqual(row["possible_through"], "1/2")
            witness = row["sure_at"]
            self.assertEqual((witness["q"], witness["gross"], witness["unfilled"]), (0, 0, 100))
            self.assertEqual(witness["last_half_cent"], "1/2")
            self.assertEqual(witness["first_over_half_cent"], "1")
            self.assertEqual(witness["first_over_mid2"], 1_000 + 2 * d)
            at = feed.bp(c, feed.cost(c, 0, 0, 1_000 + d))
            over = feed.bp(c, feed.cost(c, 0, 0, witness["first_over_mid2"]))
            self.assertEqual(at, 10)
            self.assertGreater(over, 10)
            self.assertEqual(api._status(row, Fraction(1, 2)), "PASS")
            self.assertEqual(api._status(row, Fraction(1)), "FAIL")

    def test_fixed_quantity_uses_opposite_gross_ends_for_buy_and_sell(self):
        buy = api.threshold(different_gross(1))
        sell = api.threshold(different_gross(-1))
        self.assertEqual(Fraction(buy["sure_through"]), Fraction("100.9793"))
        self.assertEqual(Fraction(buy["possible_through"]), Fraction("101.9796"))
        self.assertEqual((buy["sure_at"]["gross"], buy["possible_at"]["gross"]), (100069, 100068))
        self.assertEqual(Fraction(sell["sure_through"]), Fraction("100.021"))
        self.assertEqual(Fraction(sell["possible_through"]), Fraction("101.0207"))
        self.assertEqual((sell["sure_at"]["gross"], sell["possible_at"]["gross"]), (99930, 99931))
        for row in (buy, sell):
            self.assertEqual(api._status(row, Fraction(101)), "UNKNOWN")
            self.assertEqual(api._status(row, Fraction(row["possible_through"])), "UNKNOWN")
            self.assertEqual(api._status(row, Fraction(102)), "FAIL")

    def test_infinite_full_fill_and_finite_unreachable_sell_grid(self):
        c = dict(different_gross(1), hi=2, visible_hi=2, blocks=[[2, 5, 1, 5]])
        mixed = api.threshold(c)
        self.assertNotEqual(mixed["sure_through"], "INF")
        self.assertEqual(mixed["possible_through"], "INF")
        self.assertEqual(mixed["possible_at"]["q"], 2)
        self.assertEqual(api._status(mixed, Fraction(5_000)), "UNKNOWN")
        full = api.threshold(dict(c, lo=2))
        self.assertEqual((full["sure_through"], full["possible_through"]), ("INF", "INF"))
        self.assertIsNone(full["sure_at"]["first_over_half_cent"])
        self.assertEqual(api._status(full, Fraction(5_000)), "PASS")

        rich_sell = dict(zero_fill(-1), shares=2, lo=1, hi=1, visible_hi=1, q0=1, g0=2_500)
        sell = api.threshold(rich_sell)
        self.assertEqual(Fraction(sell["sure_through"]), Fraction("2000.25"))
        self.assertEqual(sell["sure_at"]["first_over_half_cent"], "4001/2")
        self.assertIsNone(sell["sure_at"]["first_over_mid2"])

    def test_archive_has_limiting_witness_and_interior_maximum(self):
        target = "AMZN-37800-BUY-2000-1000"
        c = next(c for c in feed.cases() if c["id"] == target)
        row = api.threshold(c)
        self.assertEqual(row["sure_through"], "90523097/3365000")
        self.assertEqual(row["possible_through"], "780479/24550")
        self.assertEqual((row["sure_at"]["q"], row["sure_at"]["gross"]), (654, 14_649_204))
        self.assertEqual((row["possible_at"]["q"], row["possible_at"]["gross"]), (1018, 22_802_800))
        self.assertLess(row["possible_at"]["q"], c["hi"])
        for name in ("sure_at", "possible_at"):
            witness = row[name]
            previous = c["mid2"] + c["d"] * int(2 * Fraction(witness["last_half_cent"]))
            first = witness["first_over_mid2"]
            q, gross = witness["q"], witness["gross"]
            self.assertLessEqual(feed.bp(c, feed.cost(c, q, gross, previous)), feed.BUDGET)
            self.assertGreater(feed.bp(c, feed.cost(c, q, gross, first)), feed.BUDGET)

    def test_missing_and_conflicting_snapshot(self):
        c = zero_fill(1)
        self.assertEqual(api.threshold(dict(c, blocks=None))["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.threshold(dict(c, side="SELL"))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.threshold(dict(c, p0=-1))

    def test_study_freezes_thresholds_before_marks_and_keeps_no_mark(self):
        a = dict(zero_fill(1), id="a", signal_id="signal_a", delay_ms=0)
        b = dict(zero_fill(-1), id="b", signal_id="signal_b", delay_ms=0,
                 lo=100, hi=100, visible_hi=100, q0=100, g0=50_000)
        calculated = []
        instrument = api.threshold

        def calculate(c):
            calculated.append(c["id"])
            return instrument(c)

        def marks():
            self.assertEqual(calculated, ["a", "b"])
            return {"signal_a": 1_002, "signal_b": None}

        with (
            patch.object(feed, "cases", return_value=iter((a, b))),
            patch.object(feed, "marks", side_effect=marks),
            patch.object(api, "threshold", side_effect=calculate),
        ):
            rows = api.study()["cases"]
        self.assertEqual((rows["a"]["panel"], rows["a"]["status"]), ("PAIRED", "FAIL"))
        self.assertEqual(rows["b"]["panel"], "NO_MARK")
        self.assertIsNone(rows["b"]["status"])
        self.assertIsNone(rows["b"]["move_cents"])
        self.assertEqual(rows["b"]["sure_through"], "INF")


if __name__ == "__main__":
    unittest.main()
