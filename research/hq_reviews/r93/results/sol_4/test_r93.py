import unittest
from fractions import Fraction as F
from pathlib import Path

from analysis import compare_pair, summarize
from examples import fixtures
from r93_sol4_execution import CENT, FEE_BP, Issue, compare_rows
from run import generate


DAY = "2021-01-04"
YEAR = "2021"
SIGNAL = "2020-12-31"
CODE = "CUSIP.ZZ0000001"


def order(model, quantity, *, close=1001, mark=1000, limit=None, date=DAY, security=CODE):
    side = "buy" if quantity > 0 else "sell"
    direction = 1 if side == "buy" else -1
    if limit is None:
        limit = mark + direction * (mark // 20)
    fill = quantity if direction * (limit - close) >= 0 else 0
    return {
        "year": YEAR, "model": model, "signal": SIGNAL, "date": date, "security_id": security,
        "side": side, "order_change": quantity, "filled": fill, "close_cents": close, "limit_cents": limit,
        "signal_mark_cents": mark, "status": "FILLED" if fill else "LIMIT_REJECT", "required_exit": False,
        "gross_micro": abs(fill) * close * CENT, "fee_micro": abs(fill) * close * FEE_BP,
        "signal_nominal_micro": abs(quantity) * mark * CENT,
        "quote_move_micro_at_order_size": quantity * (close - mark) * CENT,
    }


def compare(left, right, dates=(DAY,)):
    return compare_rows(left, right, YEAR, "H", "M", dates)


class ExecutionTests(unittest.TestCase):
    def test_equal_bps_and_different_money(self):
        result = compare([order("H", 250)], [order("M", 100)])
        (row,) = result["rows"]
        self.assertEqual((row["common_quantity"], row["left_remainder_quantity"], row["right_remainder_quantity"]),
                         (100, 150, 0))
        total = result["totals"]
        self.assertEqual((total["quote_move_diff_micro"], total["quote_move_diff_bp"]), (1500000, "0"))
        self.assertEqual((total["left_quote_move_bp"], total["right_quote_move_bp"]), ("10", "10"))
        self.assertEqual(row["common_left_fees_micro"], 300300)
        self.assertEqual(row["common_left_fees_micro"], row["common_right_fees_micro"])

    def test_opposite_sides_stay_separate(self):
        result = compare([order("H", 100)], [order("M", -150)])
        self.assertEqual(result["totals"]["opposite_date_security"], 1)
        self.assertEqual(len(result["rows"]), 2)
        self.assertTrue(all(row["common_quantity"] == 0 and row["opposite_sides"] for row in result["rows"]))
        self.assertEqual(result["by_part"]["opposite_side"]["quote_move_diff_micro"], 2500000)

    def test_not_matched_across_days_or_codes(self):
        another = "2021-01-05"
        left = [order("H", 100), order("H", 10, security="CUSIP.ZZ0000002")]
        right = [order("M", 80, date=another), order("M", 15, security="CUSIP.ZZ0000003")]
        result = compare(left, right, (DAY, another))
        self.assertTrue(all(r["common_quantity"] == 0 and not r["opposite_sides"] for r in result["rows"]))
        self.assertEqual(result["totals"]["order_keys"], 4)

    def test_rejected_quote_has_zero_execution_and_no_relative_denominator(self):
        result = compare([order("H", 100, close=1051)], [order("M", 100, close=1051, limit=1060)])
        total = result["totals"]
        self.assertEqual(total["left_signal_nominal_micro"], 0)
        self.assertEqual(total["left_quote_move_micro"], 0)
        self.assertEqual(total["quote_move_diff_micro"], -51000000)
        self.assertIsNone(total["left_quote_move_bp"])
        self.assertEqual(total["diff_bp_status"], "UNKNOWN")
        self.assertEqual(result["rows"][0]["common_quantity"], 0)

    def test_conflicting_prices_and_duplicate_are_stop(self):
        for inputs, reason in (
            (([order("H", 10)], [order("M", 10, close=1002)]), "COMMON_DATE_PRICE_CONFLICT"),
            (([order("H", 10), order("H", -10)], []), "DUPLICATE_DATE_SECURITY"),
            (([order("H", 10, date="2021-01-05")], []), "EXECUTION_OUTSIDE_COMMON_BOUNDARY"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(Issue, reason) as caught:
                compare(*inputs)
            self.assertEqual(caught.exception.status, "STOP")

    def test_source_nominal_and_fee_are_verified(self):
        left = order("H", 100)
        for key in ("gross_micro", "fee_micro", "signal_nominal_micro", "quote_move_micro_at_order_size"):
            bad = dict(left)
            bad[key] += 1
            with self.subTest(key=key), self.assertRaisesRegex(Issue, "MONEY_CONFLICT") as caught:
                compare([bad], [])
            self.assertTrue(caught.exception.key.endswith(f"/{key}"))

    def test_unknown_mark_is_not_zero(self):
        bad = dict(order("H", 100), signal_mark_cents=None)
        with self.assertRaises(Issue) as caught:
            compare([bad], [])
        self.assertEqual(caught.exception.status, "UNKNOWN")

    def test_no_orders_on_a_confirmed_date_are_known_zero_amounts(self):
        result = compare([], [])
        self.assertEqual((result["status"], result["transitions"]), ("OK", 1))
        self.assertEqual(result["totals"]["quote_move_diff_micro"], 0)
        self.assertIsNone(result["totals"]["quote_move_diff_bp"])
        self.assertEqual(result["daily"][0]["date"], DAY)


class PairTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[5]

    @classmethod
    def setUpClass(cls):
        _, cls.books = next(fixtures(cls.ROOT))
        cls.tables = generate(cls.ROOT)

    def test_r92_summary_and_r93_pair_on_isolated_close(self):
        h, m, b = (self.books[name] for name in ("H", "M", "B"))
        baseline = summarize(h)
        self.assertEqual((baseline["status"], baseline["transitions"]), ("OK", 1))
        self.assertIn("loss_before_first_refusal", baseline)
        self.assertIn("signal_weighted", baseline)
        result = compare_pair(h, m)
        inverse = compare_pair(m, h)
        self.assertEqual((result["status"], result["through"], result["transitions"]), ("OK", h["available_through"], 1))
        totals = result["totals"]
        self.assertEqual(totals["quote_move_diff_micro"], -1500000)
        self.assertEqual(totals["quote_move_diff_bp"], "0")
        self.assertEqual(inverse["totals"]["quote_move_diff_micro"], -totals["quote_move_diff_micro"])
        zero = compare_pair(h, b)
        self.assertEqual(zero["totals"]["right_signal_nominal_micro"], 0)
        self.assertEqual(zero["totals"]["diff_bp_status"], "UNKNOWN")

    def test_only_initial_confirmation_means_unknown(self):
        h, m = (self.books[name] for name in ("H", "M"))
        before = [dict(p, days=[], available_through=p["initial"]["date"]) for p in (h, m)]
        result = compare_pair(*before)
        self.assertEqual((result["status"], result["transitions"]), ("UNKNOWN", 0))
        self.assertIsNone(result["totals"]["gross_diff_micro"])
        self.assertEqual(result["issues"][0]["reason"], "NO_COMMON_TRANSITION")

    def test_different_boundaries_and_contaminated_tail_stop_before_reading_tape(self):
        h, m = (self.books[name] for name in ("H", "M"))
        before = dict(m, days=[], available_through=m["initial"]["date"])
        self.assertEqual(compare_pair(h, before)["issues"][0]["reason"], "DIFFERENT_PREFIX_LENGTHS")
        other = [dict(p, days=[*p["days"], object()]) for p in (h, m)]
        result = compare_pair(*other)
        self.assertEqual((result["status"], result["issues"][0]["reason"]), ("STOP", "PREFIX_BOUNDARY_MISMATCH"))

    def test_path_or_calendar_disagreement_keeps_reason(self):
        h, m = (self.books[name] for name in ("H", "M"))
        changed = dict(m, calendar=m["calendar"][1:])
        self.assertEqual(compare_pair(h, changed)["issues"][0]["reason"], "DIFFERENT_CALENDARS")
        stopped = dict(m, status="UNKNOWN", issues=[{"key": "close", "reason": "MISSING_PRICE"}])
        result = compare_pair(h, stopped)
        self.assertEqual((result["status"], result["issues"][0]["reason"]), ("UNKNOWN", "MISSING_PRICE"))

    def test_all_six_pairs_close_to_their_components(self):
        tables = self.tables
        self.assertEqual(tables["summary"]["archive_order_rows"], 393)
        self.assertEqual(len(tables["pairs"]), 6)
        self.assertEqual(len(tables["daily"]), 72)
        for row in tables["pairs"]:
            parts = [r for r in tables["parts"] if (r["year"], r["pair"]) == (row["year"], row["pair"])]
            for name in ("gross_diff_micro", "fees_diff_micro", "quote_move_diff_micro"):
                self.assertEqual(sum(r[name] for r in parts), row[name])
                self.assertEqual(parts[0][name], 0)
            self.assertEqual(sum(F(r["quote_move_contribution_bp_on_book_bases"]) for r in parts),
                             F(row["quote_move_diff_bp"]))
        self.assertEqual(next(r for r in tables["pairs"] if r["year"] == "2019" and r["pair"] == "H-B")["quote_move_diff_micro"], -1540000)

    def test_extreme_rows_and_opposite_relative_conclusion(self):
        tables = self.tables
        summary = tables["summary"]
        self.assertEqual(summary["largest_absolute_quote_move_diff_micro"], 40860000)
        extreme = [row for row in tables["extreme_rows"] if row["pair"] == "H-B"]
        self.assertEqual({row["date"] for row in extreme}, {"2021-06-01"})
        self.assertEqual(sum(row["quote_move_diff_micro"] for row in extreme), -40860000)
        row = next(r for r in tables["daily"] if r["pair"] == "H-B" and r["date"] == "2019-11-01")
        self.assertEqual(row["quote_move_diff_micro"], -1310000)
        self.assertGreater(F(row["quote_move_diff_bp"]), 0)


if __name__ == "__main__":
    unittest.main()
