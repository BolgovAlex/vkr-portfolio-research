"""Авторские проверки общего ключа, направлений и покрытия"""

import unittest

from pairs import FEES, pair_tables


def trade(model, issue, shares, price_change=1, execution="2020-01-02"):
    return {
        "model": model, "signal": "2019-12-31", "execution": execution,
        "security_id": issue, "symbol": issue, "signed_qty": shares,
        "mark_cents": 10_000, "price_cents": 10_000 + price_change,
    }


def rows_for(tables, file, pair="B-M", fee=10):
    return [row for row in tables[file] if (row["pair"], row["fee_bp"]) == (pair, fee)]


class PairTimingTests(unittest.TestCase):
    def setUp(self):
        self.statuses = {(model, fee): "FIXED" for model in ("H", "B", "M") for fee in FEES}

    def test_sides_common_and_one_book(self):
        trades = [
            trade("B", "A", 5, 4), trade("M", "A", 3, 4),
            trade("B", "B", 4, -5), trade("M", "B", -2, -5),
            trade("B", "C", 1), trade("M", "D", -2),
            trade("B", "E", -3), trade("M", "E", -4),
        ]
        rows = rows_for(pair_tables(trades, self.statuses), "pair_keys.csv")
        a, b, c, d, e = rows
        self.assertEqual((a["category"], a["common_qty"]), ("SAME_DIRECTION", 3))
        self.assertEqual(a["left_common_movement_micro"], 120_000)
        self.assertEqual(a["common_movement_micro"], 0)
        self.assertEqual(a["residual_movement_micro"], 80_000)
        self.assertEqual((b["category"], b["common_qty"]), ("OPPOSITE_DIRECTION", 0))
        self.assertEqual(b["movement_micro"], -300_000)
        self.assertEqual((c["category"], d["category"]), ("LEFT_ONLY", "RIGHT_ONLY"))
        self.assertEqual(d["movement_micro"], 20_000)
        self.assertEqual((e["common_signed_qty"], e["right_residual_signed_qty"]), (-3, -1))
        self.assertEqual(e["movement_micro"], 10_000)

    def test_cross_date_cancellation_and_minimal_cover(self):
        trades = [
            trade("B", "A", 8), trade("M", "A", 5, execution="2020-02-03"),
            trade("B", "B", 5), trade("M", "C", 4),
        ]
        tables = pair_tables(trades, self.statuses)
        a, b, c = rows_for(tables, "pair_issues.csv")
        self.assertEqual(
            [a[field] for field in ("positive_dates_micro", "negative_dates_micro",
                                    "cross_date_cancel_micro", "movement_micro")],
            [80_000, -50_000, 50_000, 30_000],
        )
        self.assertEqual([row["in_min_cover"] for row in (a, b, c)], [0, 1, 0])
        overview, = rows_for(tables, "pair_timing.csv")
        self.assertEqual(overview["movement_micro"], 40_000)
        self.assertEqual(overview["opposing_issue_abs_micro"], 40_000)
        self.assertEqual(overview["opposing_key_abs_micro"], 90_000)
        self.assertEqual((overview["cover_min_issues"], overview["cover_symbols"]), (1, "B"))
        self.assertEqual(overview["cover_abs_micro"], 50_000)

    def test_negative_net_requires_two_issues(self):
        trades = [trade("M", "Z", 5), trade("M", "A", 5), trade("B", "C", 1)]
        overview, = rows_for(pair_tables(trades, self.statuses), "pair_timing.csv")
        self.assertEqual(overview["movement_micro"], -90_000)
        self.assertEqual(overview["cover_min_issues"], 2)
        self.assertEqual(overview["cover_symbols"], "A|Z")
        self.assertEqual(overview["cover_prev_abs_micro"], 50_000)
        self.assertEqual(overview["cover_abs_micro"], 100_000)

    def test_zero_net_keeps_both_directions(self):
        trades = [trade("B", "A", 4), trade("M", "B", 4)]
        overview, = rows_for(pair_tables(trades, self.statuses), "pair_timing.csv")
        self.assertEqual(overview["direction"], 0)
        self.assertEqual(overview["cover_min_issues"], 0)
        self.assertEqual(overview["positive_issues_micro"], 40_000)
        self.assertEqual(overview["negative_issues_micro"], -40_000)
        self.assertIsNone(overview["opposing_issue_abs_micro"])

    def test_fixed_pair_status_and_conflicting_duplicates(self):
        self.statuses["M", 10] = "PRO_FORMA"
        record = trade("M", "A", 1)
        overview, = rows_for(pair_tables([record], self.statuses), "pair_timing.csv")
        self.assertEqual(overview["status"], "PRO_FORMA")
        with self.assertRaisesRegex(ValueError, "Дублированная"):
            pair_tables([record, record], self.statuses)


if __name__ == "__main__":
    unittest.main()
