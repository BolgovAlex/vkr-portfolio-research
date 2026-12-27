"""Проверки контракта и искусственных примеров R76 по ручному расчету"""

from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
import importlib.util
from math import lcm
from pathlib import Path
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r76_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load_runner()
adapter = run.adapter
ROOT = Path(__file__).resolve().parents[5]


def zeros():
    return {
        "op": "claims",
        "model": "H",
        "regime": "1",
        "complete": True,
        "rows": [{
            "date": date,
            "earned_micro": 0,
            "paid_micro": 0,
            "rights_micro": 0,
            "nav_micro": adapter.START_MICRO,
        } for date in adapter.SESSIONS],
    }


class ClaimsContract(unittest.TestCase):
    def assert_issue(self, request, status, reason):
        self.assertEqual(adapter.process(request), {"status": status, "reason": reason})

    def test_calendar_has_252_transitions_and_excludes_initial_mark(self):
        calendar, _, versions = run.read_inputs(ROOT)
        self.assertEqual(len(calendar), 252)
        self.assertEqual((calendar[0], calendar[-1]), ("2020-01-02", "2020-12-30"))
        self.assertNotIn("2019-12-31", calendar)
        self.assertEqual(len(set(calendar)), 252)
        self.assertEqual(versions["base_commit"], run.BASE_COMMIT)

    def test_zero_rights(self):
        self.assertEqual(adapter.process(zeros()), {
            "status": "OK",
            "earned_micro": 0,
            "paid_micro": 0,
            "terminal_rights_micro": 0,
            "max_rights_micro": 0,
            "peak_date": None,
            "days_open": 0,
            "mean_rights_bp": "0",
            "capital_days_micro": 0,
            "omission_bp": "0",
        })
        result = run.wait_bounds(adapter.SESSIONS, [])
        self.assertIsNone(result["mean_wait_lower_sessions"])
        self.assertIsNone(result["mean_wait_upper_sessions"])
        self.assertEqual(result["exact_wait_status"], "UNDEFINED")

    def test_earned_and_paid_same_close(self):
        request = zeros()
        first = request["rows"][0]
        first["earned_micro"] = first["paid_micro"] = 1
        result = adapter.process(request)
        self.assertEqual((result["earned_micro"], result["paid_micro"]), (1, 1))
        self.assertEqual(result["capital_days_micro"], 0)
        self.assertIsNone(result["peak_date"])

    def test_first_positive_maximum_and_rights_equal_nav(self):
        request = zeros()
        a, b, c = request["rows"][:3]
        a.update(earned_micro=10, rights_micro=10, nav_micro=10)
        b.update(rights_micro=10, nav_micro=15)
        c.update(paid_micro=10)
        result = adapter.process(request)
        self.assertEqual(result["peak_date"], a["date"])
        self.assertEqual(result["max_rights_micro"], 10)
        self.assertEqual(result["days_open"], 2)
        self.assertEqual(result["capital_days_micro"], 20)
        self.assertEqual(result["mean_rights_bp"], str(Fraction(10_000, 252) * (1 + Fraction(2, 3))))

    def test_exact_ratio_with_large_denominator(self):
        request = zeros()
        step = lcm(*range(1, len(adapter.SESSIONS)))
        for index, row in enumerate(request['rows'], start=1):
            row.update(rights_micro=1, nav_micro=1 + step * index)
        request['rows'][0]['earned_micro'] = 1
        result = adapter.process(request)
        self.assertEqual(result['status'], 'OK')
        numerator, denominator = result['mean_rights_bp'].split('/')
        self.assertGreater(len(denominator), 4300)
        expected = sum(Fraction(1, row['nav_micro']) for row in request['rows']) * Fraction(10_000, 252)
        self.assertEqual(Fraction(Decimal(numerator)) / Fraction(Decimal(denominator)), expected)

    def test_missing_prefix_calendar_date_and_amounts(self):
        request = zeros()
        self.assert_issue(
            {**request, "complete": False, "rows": request["rows"][:22]}, "UNKNOWN", "incomplete_year",
        )
        self.assert_issue(
            {**request, "rows": request["rows"][:22]}, "UNKNOWN", "missing_date:2020-02-04",
        )
        request["rows"][3]["paid_micro"] = None
        self.assert_issue(request, "UNKNOWN", "missing_value:paid_micro:row:4")
        del request["rows"][3]["paid_micro"]
        self.assert_issue(request, "UNKNOWN", "missing_value:paid_micro:row:4")

    def test_missing_date_does_not_invent_transitions(self):
        request = zeros()
        for row in request["rows"][1:]:
            row["rights_micro"] = 1
        request["rows"].pop(1)
        self.assert_issue(request, "UNKNOWN", "missing_date:2020-01-03")

    def test_duplicate_swap_and_outside_calendar(self):
        request = zeros()
        rows = request["rows"]
        self.assert_issue(
            {**request, "rows": [*rows[:2], rows[0], *rows[2:]]}, "STOP", "duplicate_date:2020-01-02",
        )
        self.assert_issue(
            {**request, "rows": [rows[1], rows[0], *rows[2:]]}, "STOP", "out_of_order:2020-01-02",
        )
        for outside in ("2019-12-31", "2020-01-04", "2020-12-31", True):
            with self.subTest(outside=outside):
                self.assert_issue(
                    {**request, "rows": [{**rows[0], "date": outside}, *rows[1:]]},
                    "STOP", "date_outside_calendar:row:1",
                )

    def test_invalid_request_metadata(self):
        request = zeros()
        for field, value, reason in (
            ("op", "other", "expected_claims_request"),
            ("model", [], "invalid_model"),
            ("regime", 0, "invalid_regime"),
            ("complete", 1, "invalid_complete_flag"),
            ("rows", {}, "invalid_rows"),
        ):
            with self.subTest(field=field):
                self.assert_issue({**request, field: value}, "STOP", reason)

    def test_amount_types_and_signs(self):
        for field in adapter.AMOUNTS:
            for value in (True, False, 1.0, "1", -1):
                with self.subTest(field=field, value=value):
                    request = zeros()
                    request["rows"][0][field] = value
                    self.assert_issue(request, "STOP", f"invalid_micro:{field}:row:1")

    def test_zero_nav_and_rights_larger_than_nav(self):
        request = zeros()
        first = request["rows"][0]
        first["nav_micro"] = 0
        self.assert_issue(request, "STOP", "nonpositive_nav:row:1")
        first.update(earned_micro=11, rights_micro=11, nav_micro=10)
        self.assert_issue(request, "STOP", "rights_exceed_nav:row:1")

    def test_contradictions_at_the_start_and_between_closes(self):
        request = zeros()
        request["rows"][0]["rights_micro"] = 1
        request["rows"].pop()
        self.assert_issue(request, "STOP", "inconsistent_rights:2020-01-02")
        request["rows"][0]["rights_micro"] = 0
        request["rows"][1]["paid_micro"] = 1
        self.assert_issue(request, "STOP", "inconsistent_rights:2020-01-03")


class SyntheticCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        calendar, cases, _ = run.read_inputs(ROOT)
        cls.requests, cls.results = run.calculate(calendar, cases)

    def test_exposure_matches_tranche_count_and_exact_daily_share(self):
        books = self.results["books"]
        for model, area, open_days, balance in (("B", 150, 5, 40), ("H", 110, 4, 0), ("M", 70, 3, 0)):
            with self.subTest(model=model):
                claims = books[model]["claims"]
                self.assertEqual(claims["capital_days_micro"], area * run.MICRO)
                self.assertEqual(claims["capital_days_micro"], books[model]["waiting"]["capital_days_from_events_micro"])
                self.assertEqual(claims["days_open"], open_days)
                self.assertEqual(claims["terminal_rights_micro"], balance * run.MICRO)
        self.assertEqual([row["closes_counted"] for row in books["B"]["waiting"]["events"]], [0, 1, 2, 2])
        self.assertEqual([row["closes_counted"] for row in books["H"]["waiting"]["events"]], [0, 1, 2, 1])
        share = Fraction(30, 100040) + 2 * Fraction(20, 100060) + 2 * Fraction(40, 100100)
        self.assertEqual(books["B"]["claims"]["mean_rights_bp"], str(share * Fraction(10_000, 252)))
        self.assertEqual(books["B"]["claims"]["omission_bp"], "4")

    def test_right_censoring_and_completed_waits(self):
        b, h, m = (self.results["books"][model]["waiting"] for model in ("B", "H", "M"))
        self.assertEqual((b["mean_wait_lower_sessions"], b["mean_wait_upper_sessions"]), ("3/2", None))
        self.assertEqual(b["exact_wait_status"], "UNKNOWN")
        self.assertEqual(b["paid_only_mean_sessions"], "7/6")
        self.assertEqual((h["mean_wait_lower_sessions"], h["mean_wait_upper_sessions"]), ("11/10", "11/10"))
        self.assertEqual((m["mean_wait_lower_sessions"], m["mean_wait_upper_sessions"]), ("7/6", "7/6"))
        future = self.results["future_example"]
        self.assertEqual((future["wait_sessions_if_paid"], future["mean_wait_sessions_if_paid"]), (4, "23/10"))

    def test_last_close_cannot_be_dropped_and_tranches_can_split(self):
        date = adapter.SESSIONS[-1]
        one_paid = {"key": "SYNTHETIC_01", "earned": date, "paid": date, "amount_micro": 1}
        one_open = {"key": "SYNTHETIC_02", "earned": date, "paid": None, "amount_micro": 1}
        result = run.wait_bounds(adapter.SESSIONS, [one_paid, one_open])
        self.assertEqual(result["capital_days_from_events_micro"], 1)
        self.assertEqual(result["mean_wait_lower_sessions"], "1/2")
        self.assertEqual(result["paid_only_mean_sessions"], "0")
        self.assertIsNone(result["mean_wait_upper_sessions"])

    def test_reversal_for_equal_accruals_and_equal_payments(self):
        b, h, m = (self.results["books"][model]["claims"] for model in ("B", "H", "M"))
        self.assertEqual(b["earned_micro"], h["earned_micro"])
        self.assertEqual(b["paid_micro"], m["paid_micro"])
        pairs = self.results["pairs"]
        for pair, accrual, payment in (("B-H", "2", "-2"), ("B-M", "5/2", "-3/2")):
            with self.subTest(pair=pair):
                self.assertEqual(pairs[pair]["order"], "REVERSED")
                self.assertEqual(pairs[pair]["accrual_gap_bp"], accrual)
                self.assertEqual(pairs[pair]["payment_only_gap_bp"], payment)

    def test_reversal_tie_and_same_order_boundaries(self):
        for left, right, left_right, right_right, order in (
            (12, 10, 4, 0, "REVERSED"),
            (10, 12, 0, 4, "REVERSED"),
            (10, 10, 4, 0, "TIE_AT_BOUNDARY"),
            (14, 10, 4, 0, "TIE_AT_BOUNDARY"),
            (15, 10, 4, 0, "SAME"),
            (10, 10, 4, 4, "SAME"),
        ):
            with self.subTest(left=left, right=right, order=order):
                result = run.compare_terminal(left, right, left_right, right_right)
                self.assertEqual(result["order"], order)

    def test_pure_call_and_published_error_shapes(self):
        request = deepcopy(self.requests["B"])
        expected = deepcopy(request)
        self.assertEqual(adapter.process(request), self.results["books"]["B"]["claims"])
        self.assertEqual(request, expected)
        errors = run.error_examples(request)
        self.assertEqual(len(errors["incomplete_prefix"]["request"]["rows"]), 22)
        self.assertEqual(errors["incomplete_prefix"]["response"]["status"], "UNKNOWN")
        self.assertEqual(errors["contradictory_first_close"]["response"]["status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
