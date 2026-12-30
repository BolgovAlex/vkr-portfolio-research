import csv
import importlib.util
import sys
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from analysis import bands, common_thresholds, extrema, submission_summary
from api import check, nominal_pass
from panel import AUGUST_PRIOR, REPLACED, Order, build
from run import CYCLE, PRIOR, run
from sensitivity import threshold


def _active(**changes):
    return {
        "year": "2020", "issue": "1", "active": "1", "signal": "2020-02-28",
        "execution": "2020-03-02", "signal_rows": "1", "signal_status": "CONDITIONAL",
        "signal_cents": "9700", "close_rows": "1", "close_status": "CONDITIONAL",
        "close_cents": "10000", **changes,
    }


def _mark(**changes):
    return {
        "issue": "1", "date": "2020-03-02", "paths": "1", "reason": "PATH", "main": "100",
        "cta_first": "100", "first_unknown": "", **changes,
    }


class APIAndThresholdTests(unittest.TestCase):
    def test_import_of_pure_api_and_limit_equality_both_sides(self):
        spec = importlib.util.spec_from_file_location("r118_check_test", HERE / "api.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for sent in (8, -8):
            with self.subTest(sent=sent):
                result = module.check(sent, Fraction(100), _active(), _mark())
                self.assertEqual(result, {
                    "r80_ok": True, "s04_ok": True, "r80_price": Fraction(100), "s04_price": Fraction(100),
                })

    def test_no_phase_fallback_or_old_unit_substitution(self):
        unavailable = check(3, Fraction(105), _active(close_rows="2"), _mark())
        self.assertIsNone(unavailable["r80_price"])
        self.assertIsNone(unavailable["r80_ok"])
        self.assertIs(unavailable["s04_ok"], True)
        unknown_unit = check(-20, Fraction(98), _active(), _mark(first_unknown="2020-02-28"))
        self.assertEqual(unknown_unit["s04_price"], Fraction(100))
        self.assertIsNone(unknown_unit["s04_ok"])
        no_main = check(3, Fraction(105), _active(), _mark(main="", reason="CTA_VS_PATH"))
        self.assertIsNone(no_main["s04_price"])
        self.assertIsNone(no_main["s04_ok"])
        self.assertIsNone(check(3, Fraction(105), _active(), {})["s04_ok"])

    def test_bad_key_phase_quantity_or_types_fail_closed(self):
        cases = (
            (3, Fraction(100), _active(), _mark(date="2020-02-28")),
            (3, Fraction(100), _active(), _mark(date="2020-03-03")),
            (3, Fraction(100), _active(), _mark(issue="2")),
            (3, Fraction(100), _active(execution="2020-02-28"), _mark()),
            (0, Fraction(100), _active(), _mark()),
            (True, Fraction(100), _active(), _mark()),
            (3, Fraction(0), _active(), _mark()),
            (3, Fraction(100), _active(close_cents="100.5"), _mark()),
        )
        for sent, limit, active, mark in cases:
            with self.subTest(sent=sent, active=active, mark=mark), self.assertRaises(ValueError):
                check(sent, limit, active, mark)

    def test_strict_and_nonstrict_at_equal_budget_and_first_cent(self):
        buy = threshold(10, Fraction(101), Fraction(100))
        sell = threshold(-10, Fraction(101), Fraction(100))
        self.assertEqual((buy.direction, buy.adverse, buy.bp, buy.step_cents), ("UP", True, 100, 101))
        self.assertEqual((sell.direction, sell.adverse, sell.bp, sell.step_cents), ("UP", False, 100, 100))
        self.assertFalse(buy.within(100))
        self.assertTrue(sell.within(100))
        down = threshold(-5, Fraction(99), Fraction(100))
        self.assertEqual((down.direction, down.adverse, down.step_cents), ("DOWN", True, 101))
        buy_down = threshold(5, Fraction(99), Fraction(100))
        self.assertEqual((buy_down.direction, buy_down.adverse, buy_down.step_cents), ("DOWN", False, 100))

    def test_partial_cent_limit_zero_gap_and_positive_cent_floor(self):
        partial = threshold(9, Fraction(20001, 200), Fraction(100))
        self.assertEqual((partial.bp, partial.step_cents), (Fraction(1, 2), 1))
        equality = threshold(-2, Fraction(1, 100), Fraction(1, 100))
        self.assertEqual((equality.direction, equality.bp, equality.adverse), ("DOWN", 0, True))
        self.assertIsNone(equality.step_cents)
        self.assertIsNone(equality.tick_bp)

    def test_common_key_updates_all_books_with_the_same_price(self):
        buy = Order(
            2020, "H", "2020-02-28", "2020-03-02", 1, True, "REGULAR_ACTIVE", 1,
            Fraction(101), None, None, Fraction(100), Fraction(100), True, True, None, None,
            threshold(1, Fraction(101), Fraction(100)),
        )
        sell = replace(
            buy, model="M", sent=-1, r80_ok=False, s04_ok=False,
            boundary=threshold(-1, Fraction(101), Fraction(100)),
        )
        row, = common_thresholds([buy, sell])
        self.assertEqual((row["first_threshold_bp"], row["first_threshold_strict"]), (100, False))
        self.assertEqual((row["first_step_changed_orders"], row["first_step_books"]), (1, "M"))
        self.assertEqual((row["first_step_cents"], row["first_signed_step_cents"]), (100, 100))
        band = next(row for row in bands([buy, sell]) if (
            row["universe"], row["move_kind"], row["budget_bp"]
        ) == ("ALL", "ANY", 100))
        self.assertEqual((band["eligible_keys"], band["eligible_orders"]), (1, 1))
        self.assertEqual((band["strict_boundary_equals_budget"], band["nonstrict_boundary_equals_budget"]), (1, 1))


class PublishedPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.coverage, cls.orders = build(ROOT / CYCLE / "shared", ROOT / PRIOR)

    def test_signal_and_next_dates_stay_separate(self):
        self.assertEqual(len(self.coverage), 720)
        selected = [row for row in self.coverage if row["active"]]
        prior = [row for row in self.coverage if not row["active"]]
        self.assertEqual((len(selected), len(prior)), (576, 144))
        self.assertTrue(all(row["r80_signal_usd"] is not None for row in selected))
        self.assertEqual(sum(row["r80_signal_usd"] == row["s04_same_signal_date_usd"] for row in selected), 329)
        self.assertTrue(all(row["r80_signal_usd"] is None for row in prior))
        self.assertTrue(all(
            row["r80_next_usd"] is not None and row["r80_next_usd"] == row["s04_next_usd"] for row in self.coverage
        ))

    def test_all_unpaired_orders_are_checked_without_inventing_fills(self):
        saved = submission_summary(self.orders)
        self.assertEqual(saved["ALL"]["orders"], 1412)
        self.assertEqual(saved["ALL"]["keys"], 657)
        self.assertEqual(saved["ALL"]["paired_equal_signed_quantity"], 1387)
        self.assertEqual(saved["ALL"]["paired_price_matches_both"], 1387)
        self.assertEqual((saved["OUTSIDE_SELECTED"]["keys"], saved["OUTSIDE_SELECTED"]["sells"]), (144, 313))
        self.assertEqual((saved["ABSENT_FILL_ROW"]["orders"], saved["ABSENT_FILL_ROW"]["keys"]), (25, 13))
        self.assertEqual(saved["ABSENT_FILL_ROW"]["both_fail_limit"], 25)
        self.assertTrue(all(order.fill_price is None for order in self.orders if order.fill_qty is None))

    def test_exact_extrema_and_budget_counts(self):
        extreme = extrema(self.orders)["ALL"]
        adverse = extreme["ADVERSE"]["smallest_continuous_boundary"]
        favorable = extreme["FAVORABLE"]["smallest_continuous_boundary"]
        self.assertEqual((adverse["issue"], adverse["threshold_bp"], adverse["first_step_cents"]),
                         (245, Fraction(264000, 4051), 133))
        self.assertEqual((favorable["issue"], favorable["threshold_bp"], favorable["first_step_cents"]),
                         (384, Fraction(270000, 16313), 27))
        self.assertEqual(extreme["ADVERSE"]["smallest_whole_cent_step"]["first_step_cents"], 70)
        self.assertEqual(extreme["FAVORABLE"]["smallest_whole_cent_step"]["first_step_cents"], 19)
        budget_rows = [row for row in bands(self.orders) if row["universe"] == "ALL" and row["move_kind"] == "ANY"]
        self.assertEqual([(row["eligible_keys"], row["eligible_orders"]) for row in budget_rows], [(0, 0), (0, 0), (10, 22)])
        self.assertEqual((budget_rows[-1]["strict_orders"], budget_rows[-1]["nonstrict_orders"]), (7, 15))

    def test_each_published_whole_cent_step_is_first(self):
        for order in self.orders:
            edge = order.boundary
            assert edge is not None and edge.step_cents is not None and order.r80_price is not None
            signed = 1 if edge.direction == "UP" else -1
            prior = order.r80_price + signed * Fraction(edge.step_cents - 1, 100)
            moved = order.r80_price + signed * Fraction(edge.step_cents, 100)
            self.assertEqual(nominal_pass(order.sent, order.limit, prior), order.r80_ok)
            self.assertNotEqual(nominal_pass(order.sent, order.limit, moved), order.r80_ok)

    def test_august_replacement_and_previous_issues_stay_separate(self):
        aug = [row for row in self.coverage if row["cohort"] == REPLACED]
        prior = [row for row in self.coverage if row["cohort"] == AUGUST_PRIOR]
        self.assertEqual({(row["signal"], row["execution"]) for row in aug}, {("2021-08-31", "2021-09-01")})
        self.assertEqual((len(aug), len(prior)), (16, 7))
        self.assertEqual(sum(row["s04_same_signal_date_usd"] is not None for row in aug), 6)
        saved = submission_summary(self.orders)
        self.assertEqual((saved[REPLACED]["orders"], saved[AUGUST_PRIOR]["orders"]), (30, 17))
        self.assertEqual(saved[REPLACED]["paired_fill_rows"], 30)

    def test_outputs_repeat_and_unpaired_quantities_are_unknown_on_disk(self):
        with tempfile.TemporaryDirectory() as temp:
            first = Path(temp) / "first"
            second = Path(temp) / "second"
            run(ROOT, first)
            run(ROOT, second)
            self.assertEqual(len(list(first.iterdir())), 8)
            for file in first.iterdir():
                self.assertEqual(file.read_bytes(), (second / file.name).read_bytes())
            with (first / "absent_fills.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 25)
            self.assertTrue(all(row["filled_shares"] == "UNKNOWN" and row["recorded_fill_usd"] == "UNKNOWN" for row in rows))


if __name__ == "__main__":
    unittest.main()
