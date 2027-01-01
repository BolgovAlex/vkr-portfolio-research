"""Авторские проверки порога, ничьей и учета комиссий"""

from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r190.results.sol_3.api import crossover, study


def _account(book, strict, flat, strict_fee=0, flat_fee=0):
    return {
        "STRICT": {
            "book": book, "scope": "STRICT", "months": 270, "end": "2019-06-28",
            "nav_usd": D(strict), "fees_usd": D(strict_fee),
        },
        "FLAT": {
            "book": book, "scope": "FLAT", "months": 300, "end": "2021-12-31",
            "nav_usd": D(flat), "fees_usd": D(flat_fee),
        },
    }


class CrossoverTests(unittest.TestCase):
    def test_published_pairs_and_nearest_threshold(self):
        result = study()
        pairs = {row["pair"]: row for row in result["pairs"]}
        self.assertEqual(list(pairs), ["H-B", "H-M", "H-E", "B-M", "B-E", "M-E"])
        self.assertEqual((result["reversal_count"], result["closest_to_tie_pair"]), (0, "H-M"))
        row = pairs["H-M"]
        self.assertEqual(D(row["strict_gap_usd"]), D("11276.72691282475"))
        self.assertEqual(D(row["continuation_gap_usd"]), D("14477.18487111225"))
        self.assertEqual(D(row["flat_gap_usd"]), D("25753.9117839370"))
        self.assertEqual(D(row["fee_gap_usd"]), D("77.555651771233"))
        self.assertEqual(D(row["tie_ratio"]).quantize(D("0.000000000001")), D("0.971329639888"))
        self.assertEqual(D(row["tie_monthly_log_bp"]).quantize(D("0.00000001")), D("-9.69646112"))
        self.assertEqual(D(row["relative_buffer_pct"]).quantize(D("0.00000001")), D("4.88026527"))
        self.assertEqual(D(pairs["B-E"]["strict_share_of_flat_gap_pct"]).quantize(D("0.00000001")),
                         D("137.02923458"))

    def test_exact_tie_and_both_sides_of_the_threshold(self):
        right = _account("R", 100000, 200000, 5, 9)
        signs = [
            ("199999.999999999", "RIGHT", True),
            ("200000.000000000", "TIE", False),
            ("200000.000000001", "LEFT", False),
        ]
        for flat, order, reversal in signs:
            with self.subTest(flat=flat):
                left = _account("L", 150000, flat, 10, 17)
                saved = deepcopy((left, right))
                row = crossover(left, right)
                self.assertEqual((row["strict_order"], row["flat_order"], row["reversed"], row["reversal_op"]),
                                 ("LEFT", order, reversal, "<"))
                self.assertEqual(row["tie_ratio_exact"],
                                 {"numerator_usd": "100000.00000000", "denominator_usd": "150000.00000000"})
                self.assertEqual(D(row["fee_gap_usd"]), 3)
                if order == "TIE":
                    self.assertEqual(row["observed_ratio"], row["tie_ratio"])
                    self.assertEqual(D(row["relative_buffer_pct"]), 0)
                    self.assertIsNone(row["strict_share_of_flat_gap_pct"])
                self.assertEqual((left, right), saved)

        swap = crossover(right, _account("L", 150000, "199999.999999999"))
        self.assertEqual((swap["strict_order"], swap["flat_order"], swap["reversal_op"], swap["reversed"]),
                         ("RIGHT", "LEFT", ">", True))

    def test_initial_tie_has_no_previous_strict_order(self):
        row = crossover(_account("L", 100000, 150000), _account("R", 100000, 140000))
        self.assertEqual((row["strict_order"], row["flat_order"]), ("TIE", "LEFT"))
        self.assertEqual(D(row["tie_ratio"]), 1)
        self.assertEqual(D(row["strict_share_of_flat_gap_pct"]), 0)
        self.assertIsNone(row["reversal_op"])
        self.assertFalse(row["reversed"])

    def test_nonpositive_nav_bad_date_and_decreasing_fee_stop(self):
        right = _account("R", 100000, 140000)
        with self.assertRaisesRegex(ValueError, "^STOP nav_usd"):
            crossover(_account("L", 0, 100000), right)
        with self.assertRaisesRegex(ValueError, "^STOP cumulative fees_usd"):
            crossover(_account("L", 100000, 120000, 100, 99), right)
        wrong = _account("L", 100000, 120000)
        wrong["FLAT"]["end"] = "2021-12-30"
        with self.assertRaisesRegex(ValueError, "^STOP horizon"):
            crossover(wrong, right)


if __name__ == "__main__":
    unittest.main()
