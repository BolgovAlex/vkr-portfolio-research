"""Авторская проверка связки и вымышленных годовых границ R75"""

from contextlib import ExitStack
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from run import HQ, analyze, verify_inputs
from study import TERMINAL_LIMIT, cent_neighbors
from synthetic import END, ORIGIN, OTHER, PAIR_FILE, PAST_END_PAY, RIGHTS_FILE, SECURITY, Bridge, load_source


ROOT = HERE.parents[4]


class BindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        context = ExitStack()
        cls.addClassCleanup(context.close)
        pair = context.enter_context(load_source(ROOT / HQ / PAIR_FILE, "r75_test_paired_use"))
        rights = context.enter_context(load_source(ROOT / HQ / RIGHTS_FILE, "r75_test_earned"))
        cls.bridge = Bridge(pair, rights)

    def setUp(self):
        self.request = self.bridge.request(21, 9_522)

    def test_isolated_bridge_keeps_valuation_and_open_right_separate(self):
        original = deepcopy(self.request)
        self.assertEqual(self.request["earned"],
                         [dict(security_id=SECURITY, origin=ORIGIN, planned=PAST_END_PAY, amount_micro=11_550_000)])
        self.assertEqual(process(self.request), dict(status="OK", used=True, claim_micro=11_550_000,
                                                     valuation_micro=1_999_620_000, planned=PAST_END_PAY))
        self.assertEqual(self.request, original)

    def test_positive_holding_with_zero_amount_and_no_holding(self):
        zero = self.bridge.request(21, 9_522, unit=0)
        self.assertEqual(len(zero["earned"]), 1)
        self.assertEqual(process(zero), dict(status="OK", used=True, claim_micro=0, valuation_micro=1_999_620_000,
                                             planned=PAST_END_PAY))
        empty = self.bridge.request(0, 9_522)
        self.assertEqual((empty["earned"], empty["prices_cents"]), ([], {}))
        self.assertEqual(process(dict(empty, projected_cents=None)),
                         dict(status="OK", used=False, claim_micro=0, valuation_micro=0, planned=None))
        self.assertEqual(process(dict(empty, prices_cents={SECURITY: 9_522}))["status"], "STOP")
        special_zero = [dict(zero["earned"][0])]
        self.assertEqual(process(dict(empty, earned=special_zero))["reason"], "UNUSED_PAIR_PRESENT_IN_RESULT")

    def test_all_four_pair_contents_are_checked(self):
        altered = dict(used=1, claim_micro=11_550_001, mark_cents=9_523, planned="2031-01-04")
        for field, value in altered.items():
            with self.subTest(field=field):
                original = self.request["pair"]
                self.assertEqual(process(dict(self.request, pair=dict(original, **{field: value})))["reason"],
                                 "PAIRED_USE_CONFLICT")
                missing = {k: v for k, v in original.items() if k != field}
                self.assertEqual(process(dict(self.request, pair=missing))["reason"], "INCOMPLETE_PAIRED_USE_RESPONSE")
        empty = self.bridge.request(0, 9_522)
        empty["pair"]["claim_micro"] = 0
        self.assertEqual(process(empty)["reason"], "PAIRED_USE_CONFLICT_FOR_ZERO_POSITION")

    def test_missing_source_and_loss_of_declared_side_differ(self):
        self.assertEqual(process(dict(self.request, pair=None))["status"], "UNKNOWN")
        self.assertEqual(process(dict(self.request, per_share_micro=None))["reason"], "MISSING_SOURCE_INPUT")
        upstream = dict(status="UNKNOWN", reason="REQUIRED_FIELD_LOST")
        self.assertEqual(process(dict(self.request, pair=upstream))["status"], "STOP")
        for field in ("earned", "prices_cents", "after_quantity", "orders"):
            missing = {k: v for k, v in self.request.items() if k != field}
            self.assertEqual(process(missing), dict(status="STOP", reason="INCOMPLETE_POST_PAIR_RESULT", fields=[field]))
        self.assertEqual(process(dict(self.request, projected_cents=None))["reason"], "MISSING_DECLARED_PROJECTION")

    def test_foreign_right_does_not_replace_target_and_duplicates_stop(self):
        row, = self.request["earned"]
        other = dict(row, security_id=OTHER)
        self.assertEqual(process(dict(self.request, earned=[other, row]))["status"], "OK")
        self.assertEqual(process(dict(self.request, earned=[other]))["reason"], "EXPECTED_ONE_MATCHING_ACCRUAL")
        self.assertEqual(process(dict(self.request, earned=[row, row]))["reason"], "EXPECTED_ONE_MATCHING_ACCRUAL")
        self.assertEqual(process(dict(self.request, earned=[dict(row, planned="2031-01-04")]))["reason"],
                         "ACCRUAL_AMOUNT_OR_TERM_CHANGED")
        self.assertEqual(process(dict(self.request, earned=[dict(row, origin=END)]))["reason"], "INVALID_EARNED_ROW")

    def test_changed_holding_orders_prices_and_invalid_types_stop(self):
        self.assertEqual(process(dict(self.request, after_quantity=20))["reason"], "QUANTITY_CHANGED")
        self.assertEqual(process(dict(self.request, orders=[{}]))["reason"], "ORDERS_ON_PAIRED_DAY")
        self.assertEqual(process(dict(self.request, prices_cents={SECURITY: 9_523}))["reason"], "PROJECTED_PRICE_MISSING_OR_CHANGED")
        self.assertEqual(process(dict(self.request, scheduled="2030-12-25"))["reason"], "INVALID_DATE_ORDER")
        for field in ("quantity", "after_quantity", "per_share_micro", "projected_cents"):
            with self.subTest(field=field):
                self.assertEqual(process(dict(self.request, **{field: True}))["status"], "STOP")
        self.assertEqual(process(dict(self.request, prices_cents={SECURITY: True}))["status"], "STOP")

    def test_absolute_import_without_working_directory_or_file_reads(self):
        code = """
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

path, bytes_json = sys.argv[1:]
where = Path.cwd()
spec = importlib.util.spec_from_file_location('r75_test_pair_result', path)
module = importlib.util.module_from_spec(spec)
with patch('builtins.open', side_effect=AssertionError('unexpected open')), \
     patch('pathlib.Path.open', side_effect=AssertionError('unexpected Path.open')):
    spec.loader.exec_module(module)
    result = module.process(json.loads(bytes_json))
assert Path.cwd() == where
print(json.dumps(result))
"""
        with TemporaryDirectory() as workdir:
            child = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(HERE / "adapter.py"),
                                    json.dumps(self.request)], cwd=workdir, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(child.stdout), process(self.request))


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.report, cls.tables, cls.sample = analyze(ROOT)

    def test_exact_price_boundaries_and_discrete_signs(self):
        price, full = self.tables["price_thresholds"]
        self.assertEqual((price["equality_cents"], price["equality_change_bp"]), ("200000/21", "-10000/21"))
        self.assertEqual((full["equality_cents"], full["equality_change_bp"]), ("199945/21", "-10055/21"))
        self.assertEqual((full["nearest_below_cents"], full["nearest_above_cents"]), (9521, 9522))
        self.assertEqual((price["nearest_below_cents"], price["nearest_above_cents"]), (9523, 9524))
        self.assertEqual(cent_neighbors(Fraction(12)), (11, 12, 13))
        self.assertEqual(cent_neighbors(Fraction(1, 3)), (None, None, 1))
        cases = self.tables["price_comparison"]
        self.assertEqual([r["p_x_cents"] for r in cases], [9521, 9522, 9523, 9524])
        self.assertEqual([r["strict_sign_reversal"] for r in cases], [False, True, True, False])
        self.assertEqual((cases[1]["value_gap_micro"], cases[1]["value_with_right_gap_micro"],
                          cases[1]["claim_gap_over_initial"]), (-380_000, 170_000, "11/2000000"))

    def test_year_cutoffs_and_strict_threshold_in_micros(self):
        below, equal, above, paid, future = self.tables["year_comparison"]
        self.assertEqual([r["x_nav_by_origin_micro"] - TERMINAL_LIMIT for r in (below, equal, above)], [-1, 0, 1])
        self.assertEqual([r["x_strict_breach_by_origin"] for r in (below, equal, above)], [True, False, False])
        self.assertTrue(all(r["x_strict_breach_by_payment"] and r["comparison_sign_reversed"] for r in (below, equal, above)))
        self.assertEqual((above["gap_by_origin_micro"], above["gap_by_payment_micro"]), (300_000, -250_000))
        self.assertEqual(equal["origin"], END)
        self.assertEqual(paid["synthetic_payment_date"], END)
        self.assertEqual(paid["gap_by_origin_micro"], paid["gap_by_payment_micro"])
        self.assertTrue(future["origin"] > END and not future["comparison_sign_reversed"])

    def test_nonnegative_components_and_exclusive_recognition(self):
        for row in self.tables["year_components"]:
            self.assertGreaterEqual(row["other_nonnegative_assets_micro"], 0)
            self.assertGreaterEqual(row["marked_position_micro"], 0)
            if row["origin"] <= END:
                self.assertEqual(row["received_cash_micro"] + row["open_right_micro"], row["right_micro"])
            else:
                self.assertEqual(row["received_cash_micro"] + row["open_right_micro"], 0)
            self.assertTrue(not row["received_cash_micro"] or not row["open_right_micro"])
            self.assertEqual(row["base_without_event_micro"] + row["received_cash_micro"] + row["open_right_micro"],
                             row["nav_by_origin_micro"])

    def test_delta_risk_moves_without_changing_paired_tail(self):
        a, b = [r for r in self.tables["year_risk"] if r["case"] == "ABOVE_LIMIT_NAV"]
        self.assertEqual((a["delta_var95_x_minus_y_micro"], b["delta_var95_x_minus_y_micro"]), (-300_000, 250_000))
        self.assertEqual((a["probability_x_lags_y"], b["probability_x_lags_y"]), ("1/9", "5/9"))
        self.assertEqual((a["paired_lag_var95_micro"], b["paired_lag_var95_micro"]), (1_000_000_000, 1_000_000_000))
        self.assertEqual((self.report["annual_admission"], self.report["actual_payment"], self.report["real_annual_risk"]),
                         ("NOT_GRANTED", "UNKNOWN", "UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
