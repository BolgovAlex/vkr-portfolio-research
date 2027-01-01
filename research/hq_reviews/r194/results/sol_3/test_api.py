"""Авторские проверки смены знаменателя, границы полосы и списаний"""

from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r194 import feed
from r194.results.sol_3.api import _category, _fee_summary, _window, carry, study


class CarryTests(unittest.TestCase):
    def test_published_counts_and_june_reconciliation(self):
        result = study()
        self.assertEqual(list(result), list(feed.PAIRS))
        expected = {
            "H-M": (17, 0, 0), "B-H": (14, 0, 0), "B-M": (27, 0, 6),
            "H-E": (22, 1, 3), "B-E": (22, 1, 1), "M-E": (19, 8, 1),
        }
        for pair, (changed, flipped, suffix_changed) in expected.items():
            with self.subTest(pair=pair):
                row = result[pair]
                self.assertEqual(row["status"], "PASS")
                self.assertEqual(row["calendar"]["n"], 253)
                self.assertEqual(row["ready"]["undefined"], 10)
                self.assertEqual(row["admission"], {"pause": 10, "mixed": 159, "full": 84})
                self.assertEqual(row["pause_unequal_growth"], 0)
                self.assertEqual(row["changed"], changed)
                self.assertEqual(row["fees"]["strict_flips"], flipped)
                self.assertEqual(row["suffix"]["calendar"]["n"], 23)
                self.assertEqual(row["suffix"]["changed"], suffix_changed)
                self.assertEqual(row["suffix"]["fees"]["strict_flips"], 0)
                full = row["full"]
                self.assertEqual(D(full["before_direct_usd"]), D(full["gap_usd"]) + D(full["fee_gap_usd"]))

        h_m = result["H-M"]["full"]
        self.assertEqual(D(h_m["gap_usd"]), D("11276.72691282475"))
        self.assertEqual(D(h_m["fee_gap_usd"]), D("298.930125946878"))
        self.assertEqual(D(h_m["before_direct_usd"]), D("11575.657038771628"))
        h_e = result["H-E"]["fees"]["flips"][0]
        self.assertEqual((h_e["start"], h_e["end"]), ("2012-12-31", "2017-12-29"))
        self.assertLess(D(h_e["net_bp"]), 0)
        self.assertGreater(D(h_e["before_direct_bp"]), 0)

    def test_exact_boundaries_and_zero_ready_months(self):
        high, low = F(201, 200) ** 7, F(200, 201) ** 7
        step = F(1, 10**80)
        self.assertEqual(_category(high, 7), "boundary")
        self.assertEqual(_category(low, 7), "boundary")
        self.assertEqual(_category(high + step, 7), "above")
        self.assertEqual(_category(low - step, 7), "below")
        self.assertEqual(_category(low + step, 7), "inside")
        self.assertEqual(_category(F(1), 0), "undefined")
        self.assertEqual(_category(F(7, 5), 0), "undefined")

    def test_addback_uses_fee_delta_and_keeps_each_opening_nav(self):
        d0, d1 = "1996-12-31", "1997-12-31"
        left = (feed.Mark(d0, 0, 0, F(100), F(5)), feed.Mark(d1, 12, 0, F(101), F(9)))
        right = (feed.Mark(d0, 0, 0, F(200), F(30)), feed.Mark(d1, 12, 0, F(204), F(32)))
        row = _window(left, right, 0, 1)
        self.assertEqual(row["ratio"], F(101, 102))
        self.assertEqual(row["before_direct_ratio"], F(105, 103))
        self.assertEqual(row["fee_effect_growth_diff"], F(3, 100))
        self.assertEqual(row["ready"], "undefined")
        self.assertEqual(_fee_summary([row])["strict_flips"], 1)

        tied = (left[0], replace(left[1], fees=F(7)))
        summary = _fee_summary([_window(tied, right, 0, 1)])
        self.assertEqual((summary["strict_flips"], summary["to_tie"]), (0, 1))

    def test_missing_fee_keeps_known_growth_and_bad_nav_stops(self):
        books = feed.books()
        left, right = books["H"], books["M"]
        missing = carry((*left[:-1], replace(left[-1], fees=None)), right)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["changed"], 17)
        self.assertEqual(missing["suffix"]["fees"]["status"], "UNKNOWN")
        self.assertIsNone(missing["suffix"]["fees"]["strict_flips"])
        self.assertEqual(D(missing["full"]["gap_usd"]), D("11276.72691282475"))
        self.assertIsNone(missing["full"]["before_direct_usd"])
        with self.assertRaisesRegex(ValueError, "^STOP NAV"):
            carry((*left[:-1], replace(left[-1], nav=F(0))), right)


if __name__ == "__main__":
    unittest.main()
