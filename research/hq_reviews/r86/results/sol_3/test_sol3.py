from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import sys
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from audit import (BASIS_UNKNOWN, MONEY_UNKNOWN, OUTSIDE, PAYMENT_OUTSIDE, UNKNOWN, InvalidInput,
                   event_key, explain_gap, mask_event, model_terms, prior_estimate, priority_example)
from run import BASE, _gap_counts, analyze, errors, index, load, match_keys, versions


def fixture(day, rate="0.5", scheduled="", *, code="CUSIP.ZZ0000001", kind="dividends", status="CONDITIONAL"):
    year = day[:4]
    return {
        "year": year, "signal": f"{int(year) - 1}-12-31", "date": day, "security_id": code,
        "kind": kind, "status": status, "cash_usd": rate, "scheduled": scheduled,
    }


def recovery_row(original, status, rate="", basis="0"):
    row = {field: original[field] for field in ("year", "signal", "date", "security_id", "kind")}
    return {
        **row, "focus": "0", "source_status": status, "scheduled": "", "result": UNKNOWN,
        "cash_failure": "0" if original["kind"] == "splits" else "1",
        "basis_failure": basis, "rate_usd": rate,
    }


class DividendAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals, cls.recovered = load(ROOT)
        cls.masks, cls.gaps, cls.checks = analyze(cls.originals, cls.recovered)
        cls.metric_rows = errors(cls.masks)
        cls.focus = [priority_example(row) for row in cls.gaps if row["focus"]]

    def test_pinned_input_provenance(self):
        record = versions(ROOT)
        self.assertEqual((record["base_commit"], len(record["sha256"])), (BASE, 18))

    def test_source_rows_and_priority_counts(self):
        self.assertEqual((len(self.originals), len(self.masks), len(self.gaps), len(self.focus)), (286, 246, 40, 20))
        self.assertEqual(self.checks, {"masks": 246, "gaps": 40})
        counts = _gap_counts(self.gaps)
        self.assertEqual((counts["unknown_dividend_rate"], counts["outside_payment"],
                          counts["admitted_rate"], counts["splits"]), (28, 10, 10, 2))
        self.assertTrue(all(row["initial_status"] == "STOP" and row["recovery_status"] == UNKNOWN
                            for row in self.gaps))
        self.assertEqual({y: sum(r["year"] == y for r in self.focus) for y in ("2019", "2021")},
                         {"2019": 10, "2021": 10})

    def test_priority_amounts_for_100_shares_keep_outside_class(self):
        amounts = {("2021-12-02", "CUSIP.713448108"): Decimal("107.50"),
                   ("2021-12-09", "CUSIP.69351T106"): Decimal("41.50"),
                   ("2021-12-09", "CUSIP.931142103"): Decimal("55.00"),
                   ("2021-12-30", "CUSIP.609207105"): Decimal("35.00")}
        observed = {(row["date"], row["security_id"]): row["source_conditional_right_usd"]
                    for row in self.focus if row["source_conditional_right_usd"] is not None}
        self.assertEqual(observed, amounts)
        for row in self.focus:
            self.assertEqual((row["test_shares"], row["actual_position"], row["actual_receipt_usd"],
                              row["actual_cash_availability"]), (100, UNKNOWN, UNKNOWN, UNKNOWN))
            if row["source_conditional_right_usd"] is not None:
                self.assertEqual(row["source_in_window_receipt"], "OUTSIDE_MODEL_WINDOW")
            else:
                self.assertIsNone(row["proxy_right_usd"])
                self.assertEqual(row["proxy_reason"], "NO_PRIOR_CONDITIONAL_DIVIDEND")

    def test_previous_rate_matches_but_prior_lag_misses_year_boundary(self):
        row = next(r for r in self.focus if r["date"] == "2021-12-02" and r["security_id"] == "CUSIP.713448108")
        self.assertEqual((row["source_rate_usd"], row["proxy_rate_usd"]), (Decimal("1.075"), Decimal("1.075")))
        self.assertEqual((row["prior_date"], row["proxy_lag_days"], row["proxy_payment_date"],
                          row["source_payment_scope"]), ("2021-09-02", 28, "2021-12-30", OUTSIDE))
        self.assertEqual(_gap_counts(self.gaps)["outside_lag_would_suggest_in_window"], 2)

    def test_split_leaves_source_rate_nonapplicable_and_blocks_crossed_basis(self):
        splits = [r for r in self.gaps if r["kind"] == "splits"]
        self.assertEqual(len(splits), 2)
        for row in splits:
            self.assertEqual((row["source_rate_status"], row["cause"], row["prior_reason"]),
                             ("NOT_APPLICABLE", "UNRESOLVED_SPLIT_BASIS", "NOT_APPLICABLE_SPLIT"))
            self.assertIsNone(row["rate_usd"])
            self.assertIsNone(row["proxy_rate_usd"])
        after = next(r for r in self.gaps if r["date"] == "2021-11-30" and r["security_id"] == "CUSIP.756109104")
        self.assertEqual((after["prior_date"], after["prior_rate_usd"], after["prior_unresolved_split_date"],
                          after["prior_reason"]), ("2021-11-01", Decimal("0.236"), "2021-11-15",
                                                   "INTERVENING_UNRESOLVED_SPLIT"))
        self.assertIsNone(after["proxy_rate_usd"])

    def test_only_one_unknown_rate_has_eligible_proxy(self):
        unknown = [row for row in self.gaps if row["source_status"] == MONEY_UNKNOWN]
        comparable = [row for row in unknown if row["proxy_rate_usd"] is not None]
        self.assertEqual(len(comparable), 1)
        row = comparable[0]
        self.assertEqual((row["date"], row["security_id"], row["prior_date"], row["proxy_rate_usd"]),
                         ("2019-12-31", "CUSIP.760759100", "2019-09-30", Decimal("0.405")))
        self.assertEqual((row["rate_usd"], row["proxy_payment_scope"], row["proxy_payment_date"]),
                         (None, OUTSIDE, ""))

    def test_exact_metrics_and_denominators(self):
        expected = {
            "2019": (125, 83, 75, "0.003886", 116, 74, 34, "1.932432"),
            "2021": (121, 74, 58, "0.012432", 121, 74, 38, "1.000000"),
            "ALL": (246, 157, 133, "0.007914", 237, 148, 72, "1.466216"),
        }
        for row in self.metric_rows:
            if row["dimension"] == "TOTAL":
                self.assertEqual((row["rate_known"], row["rate_covered"], row["rate_exact"], row["rate_usd_mae"],
                                  row["lag_known"], row["lag_covered"], row["lag_exact"], row["lag_days_mae"]),
                                 expected[row["year"]])
        total = next(r for r in self.metric_rows if (r["year"], r["dimension"]) == ("ALL", "TOTAL"))
        self.assertEqual((total["rate_usd_max_abs_error"], total["lag_days_max_abs_error"]),
                         (Decimal("0.2"), 26))

    def test_all_compared_events_cross_months_and_empty_group_keeps_unknown(self):
        row = next(r for r in self.metric_rows if (r["year"], r["group"]) == ("ALL", "DIFFERENT_MONTH"))
        self.assertEqual((row["rate_covered"], row["lag_covered"]), (157, 148))
        same = next(r for r in self.metric_rows if (r["year"], r["group"]) == ("ALL", "SAME_MONTH"))
        self.assertEqual((same["n_masks"], same["rate_usd_mae"], same["lag_days_mae"],
                          same["rate_status"], same["lag_status"]), (0, None, None, UNKNOWN, UNKNOWN))

    def test_first_target_cannot_use_itself_or_a_future_rate(self):
        first = fixture("2021-01-08", "0.1", "2021-01-30")
        future = fixture("2021-01-09", "0.8", "2021-02-01")
        result = mask_event(first, [future, first])
        self.assertEqual((result["rate_usd"], result["lag_days"]), (Decimal("0.1"), 22))
        self.assertEqual(result["prior_reason"], "NO_PRIOR_CONDITIONAL_DIVIDEND")
        self.assertIsNone(result["rate_usd_error"])
        self.assertIsNone(result["lag_days_error"])

    def test_last_confirmed_same_code_same_year_only(self):
        target = fixture("2021-09-08", "0.5", "2021-09-20")
        prior = fixture("2021-06-08", "0.6", "2021-06-21")
        sources = [
            fixture("2019-12-20", "2.5", "OUTSIDE"),
            prior,
            fixture("2021-09-01", "0", "2021-09-10"),
            fixture("2021-09-02", "0.9", "2021-09-16", code="CUSIP.ZZ0000002"),
            fixture("2021-09-03", "1.5", "2021-09-16", status="STOP"),
            target,
            fixture("2021-09-24", "0.42", "2021-10-08"),
        ]
        estimate = prior_estimate(target, sources)
        self.assertEqual(estimate, prior_estimate(target, [prior]))
        self.assertEqual((estimate["prior_date"], estimate["proxy_rate_usd"], estimate["proxy_lag_days"]),
                         ("2021-06-08", Decimal("0.6"), 13))
        report = mask_event(target, sources)
        self.assertEqual((report["rate_usd_error"], report["lag_days_error"]), (Decimal("0.1"), 1))

    def test_confirmed_zero_rate_is_excluded_but_zero_lag_is_numeric(self):
        self.assertIsNone(model_terms(fixture("2021-02-01", "0", "2021-02-01")))
        source = fixture("2021-02-02", "0.20", "2021-02-02")
        target = fixture("2021-05-04", "0.21", "2021-05-04")
        out = mask_event(target, [source])
        self.assertEqual((out["lag_days"], out["prior_lag_days"], out["lag_days_exact"]), (0, 0, 1))

    def test_filtered_cash_zero_is_not_a_source_rate(self):
        original = fixture("2021-12-14", status="STOP")
        for status in (MONEY_UNKNOWN, PAYMENT_OUTSIDE):
            row = explain_gap(recovery_row(original, status, "0.00"), original, [])
            self.assertIsNone(row["rate_usd"])
            self.assertEqual(row["source_rate_status"], UNKNOWN)
        row = explain_gap(recovery_row(original, MONEY_UNKNOWN, "0.8"), original, [])
        self.assertIsNone(row["rate_usd"])
        blocked = explain_gap(recovery_row(original, PAYMENT_OUTSIDE, "0.8", basis="1"), original, [])
        self.assertIsNone(blocked["rate_usd"])
        self.assertEqual(blocked["source_payment_scope"], OUTSIDE)

    def test_outside_rate_mask_and_donor_keep_exact_lag_unknown(self):
        other_year = fixture("2021-12-20", "0.5", "2022-01-05")
        self.assertEqual((model_terms(other_year).payment_scope, model_terms(other_year).scheduled),
                         (OUTSIDE, ""))
        control = fixture("2021-12-29", "0.5", "OUTSIDE")
        row = mask_event(control, [other_year])
        self.assertEqual((row["rate_usd_exact"], row["lag_days"], row["prior_lag_days"],
                          row["lag_days_abs_error"], row["scheduled"]), (1, None, None, None, ""))

    def test_unresolved_split_in_other_code_or_future_is_ignored(self):
        target = fixture("2021-10-01", "0.125", "2021-10-16")
        prior = fixture("2021-08-30", "0.15", "2021-09-15")
        later = fixture("2021-10-02", "", kind="splits", status="STOP")
        other = fixture("2021-09-02", "", kind="splits", status="STOP", code="CUSIP.ZZ0000002")
        self.assertEqual(prior_estimate(target, [later, other, prior]), prior_estimate(target, [prior]))
        original_split = fixture("2021-12-01", "", kind="splits", status="STOP")
        row = explain_gap(recovery_row(original_split, BASIS_UNKNOWN, basis="1"), original_split, [prior])
        self.assertEqual((row["prior_date"], row["prior_reason"]),
                         ("", "NOT_APPLICABLE_SPLIT"))

    def test_missing_and_duplicate_keys_stop(self):
        row = fixture("2021-09-01", "0.35", "2021-09-29")
        with self.assertRaisesRegex(InvalidInput, "DUPLICATE_KEY"):
            index([row, row.copy()], "events")
        with self.assertRaisesRegex(InvalidInput, "KEY_SET_MISMATCH"):
            match_keys({event_key(row): row}, {}, "events")

    def test_input_order_and_input_mutation(self):
        before = deepcopy(self.originals)
        reversed_events = dict(reversed(list(self.originals.items())))
        self.assertEqual(analyze(reversed_events, self.recovered), (self.masks, self.gaps, self.checks))
        self.assertEqual(self.originals, before)


if __name__ == "__main__":
    unittest.main()
