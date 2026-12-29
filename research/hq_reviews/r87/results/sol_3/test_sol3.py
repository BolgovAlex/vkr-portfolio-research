from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from audit import (MATCH, CONFLICT, OUTSIDE, UNKNOWN, InvalidInput, analyze_event, compatible_scale,
                   row_key, tolerance)
from run import BASE, compute, evidence_row, index, load, same_keys, sensitivity_row, statistics, versions


def instance():
    key = {"year": "2021", "signal": "2021-08-31", "date": "2021-09-10", "security_id": "CUSIP.ZZ0000001"}
    event = {
        **key, "symbol": "ZZZ", "event_n": "1", "terms_n": "0", "provider_amount": "0.5",
        "independent_amount": "0.5", "currency": "USD", "tier": "SYNTHETIC_TIER", "has_source_hash": "1",
        "provider_pay": "2021-09-30", "primary_amount": "", "primary_pay": "",
    }
    link = {
        **key, "symbol": "ZZZ", "v1_security_id": "US.ZZ.COMMON",
        "scale": "1", "anchor_utc": "2021-08-31T23:00:00+00:00", "status": "SIGNAL_ONLY",
    }
    close = {**key, "factor": "1.0", "cash_failure": "1", "basis_failure": "0"}
    return event, link, close


class DividendComponentsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load(ROOT)
        cls.rows = compute(*cls.inputs)
        cls.total = statistics(cls.rows)

    def test_pinned_input_provenance(self):
        found = versions(ROOT)
        self.assertEqual((found["base_commit"], len(found["sha256"])), (BASE, 14))

    def test_pinned_scale_before_after_and_window_counts(self):
        total = self.total
        self.assertEqual((total["n"], total["dates"]), (20, 19))
        self.assertEqual(total["unscaled_check"], {MATCH: 19, CONFLICT: 1})
        self.assertEqual(total["scaled_check"], {MATCH: 4, CONFLICT: 16})
        self.assertEqual(total["scale_by_payment_scope"],
                         {"CONFLICT|IN_WINDOW": 15, "CONFLICT|OUTSIDE": 1, "MATCH|OUTSIDE": 4})
        self.assertEqual(total["projected_status"], {"STOP": 20})
        self.assertTrue(all(r["r86_event_result"] == r["full_s04_cause"] == UNKNOWN for r in self.rows))

    def test_five_outside_dates_and_source_inputs(self):
        total = self.total
        self.assertEqual(total["payment_scope"], {"IN_WINDOW": 15, OUTSIDE: 5})
        self.assertEqual(total["lag_in_window"], {"n": 15, "min_days": 14, "max_days": 32})
        self.assertEqual(total["reference_sources"], {"INDEPENDENT_RATE": 20})
        self.assertEqual(total["reference_tiers"], {
            "two_secondary_vendors_agree_not_primary_certification": 17,
            "exchange_API_nominal_cash": 3,
        })
        for row in self.rows:
            self.assertEqual((row["event_n"], row["terms_n"], row["currency"], row["has_source_hash"]),
                             (1, 0, "USD", "1"))
            self.assertEqual((row["signal_link_check"], row["quantity_factor"],
                              row["event_date_identity"], row["payment_source"]),
                             (MATCH, Fraction(1), UNKNOWN, "PROVIDER_PAY"))
            if row["payment_scope"] == OUTSIDE:
                self.assertEqual((row["payment_date"], row["payment_lag_days"]), ("", None))

    def test_compound_dte_and_reversal_wmt(self):
        dte = next(r for r in self.rows if (r["date"], r["symbol"]) == ("2019-12-13", "DTE"))
        self.assertEqual((dte["unscaled_check"], dte["scale_check"], dte["payment_scope"]),
                         (MATCH, CONFLICT, OUTSIDE))
        self.assertEqual(dte["observed_blockers"], "SCALED_AMOUNT_CONFLICT|PAYMENT_OUTSIDE_WINDOW")
        wmt = next(r for r in self.rows if (r["date"], r["symbol"]) == ("2021-12-09", "WMT"))
        self.assertEqual((wmt["unscaled_check"], wmt["scale_check"], wmt["payment_scope"]),
                         (CONFLICT, MATCH, OUTSIDE))
        self.assertEqual(wmt["provider_scaled_usd"], Fraction("0.183333") * Fraction("2.999999909109471"))
        self.assertEqual(wmt["observed_blockers"], "PAYMENT_OUTSIDE_WINDOW")

    def test_nee_interval_and_100_share_difference(self):
        row = next(r for r in self.rows if (r["date"], r["symbol"]) == ("2019-02-27", "NEE"))
        self.assertEqual((row["interval"].lower, row["interval"].upper),
                         (Fraction("0.998368"), Fraction("1.001632")))
        self.assertFalse(row["interval"].contains(row["scale"]))
        conditional = sensitivity_row(row)
        self.assertEqual(conditional["reference_right_usd"], Fraction("31.25"))
        self.assertEqual(conditional["provider_scaled_right_usd"],
                         Fraction("31.25") * Fraction("3.9999999066132776"))
        self.assertEqual(conditional["actual_receipt_usd"], UNKNOWN)

    def test_absolute_and_relative_caps_at_exact_boundaries(self):
        self.assertEqual(tolerance(Fraction("1.02")), Fraction("0.00051"))
        self.assertEqual(tolerance(Fraction("1.075")), Fraction("0.0005375"))
        for relevant in ("1", "2"):
            with self.subTest(reference=relevant):
                event, link, close = instance()
                event.update(provider_amount=relevant, independent_amount=relevant)
                r = Fraction(relevant)
                eps = tolerance(r) / r
                self.assertEqual(compatible_scale(r, r).lower, 1 - eps)
                for scale, expected in ((1 - eps, MATCH), (1 + eps, MATCH),
                                        (1 + eps + Fraction("0.00000000001"), CONFLICT)):
                    # Все числа этой пробы имеют конечную простую десятичную запись
                    link["scale"] = str(Decimal(scale.numerator) / Decimal(scale.denominator))
                    got = analyze_event(event, link, close)
                    self.assertEqual(got["scale_check"], expected)

    def test_zeros_have_explicit_empty_all_positive_and_open_boundary_cases(self):
        all_positive = compatible_scale(Fraction(0), Fraction(0))
        self.assertEqual(all_positive.state, "ALL_POSITIVE")
        self.assertFalse(all_positive.contains(Fraction(0)))
        self.assertTrue(all_positive.contains(Fraction(100)))
        self.assertEqual(compatible_scale(Fraction(0), Fraction(1)).state, "EMPTY")
        positive_amount = compatible_scale(Fraction(1), Fraction(0))
        self.assertTrue(positive_amount.contains(Fraction("0.00051")))
        self.assertFalse(positive_amount.contains(Fraction(0)))

        event, link, close = instance()
        event["provider_amount"] = "0"
        zero = analyze_event(event, link, close)
        self.assertEqual((zero["provider_scaled_usd"], zero["scale_check"]), (0, CONFLICT))

    def test_missing_amount_and_reference_are_unknown(self):
        event, link, close = instance()
        event["provider_amount"] = ""
        missing = analyze_event(event, link, close)
        self.assertEqual((missing["provider_scaled_usd"], missing["scale_check"], missing["interval"].state),
                         (None, UNKNOWN, UNKNOWN))
        self.assertEqual(missing["projection_status"], UNKNOWN)
        event.update(provider_amount="0.5", independent_amount="")
        other = analyze_event(event, link, close)
        self.assertEqual((other["provider_scaled_usd"], other["reference_usd"], other["scale_check"]),
                         (Fraction("0.5"), None, UNKNOWN))

    def test_missing_frozen_scale_keeps_compatible_interval(self):
        event, link, close = instance()
        link["scale"] = ""
        missing = analyze_event(event, link, close)
        self.assertEqual((missing["unscaled_check"], missing["scale_check"], missing["interval"].state),
                         (MATCH, UNKNOWN, "BOUNDED"))
        self.assertEqual(missing["interval"].lower, Fraction("0.99898"))

    def test_primary_priority_is_separate_for_amount_and_date(self):
        event, link, close = instance()
        event.update(terms_n="1", primary_amount="0.4", primary_pay="OUTSIDE")
        pick = analyze_event(event, link, close)
        self.assertEqual((pick["reference_usd"], pick["reference_source"], pick["scale_check"]),
                         (Fraction("0.4"), "PRIMARY_TERMS", CONFLICT))
        self.assertEqual((pick["payment_scope"], pick["payment_source"]), (OUTSIDE, "PRIMARY_TERMS"))
        event["primary_amount"] = ""
        pick = analyze_event(event, link, close)
        self.assertEqual((pick["reference_source"], pick["scale_check"], pick["payment_source"]),
                         ("INDEPENDENT_RATE", MATCH, "PRIMARY_TERMS"))
        event.update(primary_amount="0.4", primary_pay="")
        pick = analyze_event(event, link, close)
        self.assertEqual((pick["reference_source"], pick["payment_source"], pick["payment_lag_days"]),
                         ("PRIMARY_TERMS", "PROVIDER_PAY", 20))

    def test_outside_and_in_year_lags(self):
        event, link, close = instance()
        event["provider_pay"] = "2021-09-10"
        same = analyze_event(event, link, close)
        self.assertEqual((same["payment_scope"], same["payment_lag_days"]), ("IN_WINDOW", 0))
        for value in ("OUTSIDE", "2022-01-03"):
            event["provider_pay"] = value
            out = analyze_event(event, link, close)
            self.assertEqual((out["payment_scope"], out["payment_date"], out["payment_lag_days"]),
                             (OUTSIDE, "", None))
        event["provider_pay"] = "2020-12-31"
        before = analyze_event(event, link, close)
        self.assertEqual((before["payment_scope"], before["payment_date"], before["payment_reason"]),
                         (CONFLICT, "", "PAYMENT_BEFORE_EVENT"))

    def test_unknown_payment_differs_from_negative_result(self):
        event, link, close = instance()
        event["provider_pay"] = ""
        unknown = analyze_event(event, link, close)
        self.assertEqual((unknown["scale_check"], unknown["payment_scope"], unknown["projection_status"]),
                         (MATCH, UNKNOWN, UNKNOWN))
        event["provider_pay"] = "2021-09-01"
        bad = analyze_event(event, link, close)
        self.assertEqual((bad["scale_check"], bad["payment_scope"], bad["projection_status"]),
                         (MATCH, CONFLICT, "STOP"))

    def test_duplicate_event_terms_or_symbol_keeps_comparisons_unknown(self):
        event, link, close = instance()
        for candidate, no_duplicate in (({**event, "event_n": "2"}, True),
                                        ({**event, "terms_n": "2"}, True), (event, False)):
            failed = analyze_event(candidate, link, close, unique_symbol=no_duplicate)
            self.assertEqual((failed["projection_status"], failed["scale_check"], failed["payment_scope"]),
                             ("STOP", UNKNOWN, UNKNOWN))

    def test_anchor_cutoff_and_link_symbol(self):
        event, link, close = instance()
        good = analyze_event(event, link, close)
        self.assertEqual(good["signal_link_check"], MATCH)
        for changes, reason in (({"anchor_utc": "2021-08-31T23:00:00.001+00:00"}, "ANCHOR_AFTER_SIGNAL_CUTOFF"),
                                ({"symbol": "ZZA"}, "EVENT_AND_SIGNAL_SYMBOL_DIFFER")):
            failed = analyze_event(event, {**link, **changes}, close)
            self.assertEqual((failed["signal_link_reason"], failed["scale_check"]), (reason, UNKNOWN))
        other = analyze_event(event, {**link, "status": UNKNOWN}, close)
        self.assertEqual((other["signal_link_check"], other["scale_check"]), (UNKNOWN, UNKNOWN))

    def test_currency_hash_and_non_unit_factor_are_separate(self):
        event, link, close = instance()
        for changes, key, expected in (({"currency": "CAD"}, "currency_check", CONFLICT),
                                       ({"has_source_hash": "0"}, "source_hash_check", CONFLICT),
                                       ({"tier": ""}, "source_tier_check", UNKNOWN)):
            failed = analyze_event({**event, **changes}, link, close)
            self.assertEqual((failed[key], failed["scale_check"]), (expected, UNKNOWN))
        nonunit = analyze_event(event, link, {**close, "factor": "2"})
        self.assertEqual((nonunit["quantity_factor_check"], nonunit["scale_check"]), (CONFLICT, UNKNOWN))

    def test_evidence_requests_target_unresolved_fields_only(self):
        queue = [evidence_row(row) for row in self.rows]
        self.assertEqual(sum(bool(row["scale_witness"]) for row in queue), 16)
        self.assertEqual(sum(bool(row["identity_witness"]) for row in queue), 20)
        self.assertTrue(all(not row["payment_witness"] for row in queue))

    def test_mismatched_and_duplicate_keys_stop(self):
        event, link, close = instance()
        with self.assertRaisesRegex(InvalidInput, "KEY_MISMATCH"):
            analyze_event(event, {**link, "date": "2021-09-11"}, close)
        with self.assertRaisesRegex(InvalidInput, "DUPLICATE_KEY"):
            index([event, event.copy()], "events")
        with self.assertRaisesRegex(InvalidInput, "KEY_SET_MISMATCH"):
            same_keys({row_key(event): event}, {}, "events")

    def test_all_inputs_unchanged_and_result_order_independent(self):
        before = deepcopy(self.inputs)
        reversed_inputs = tuple(dict(reversed(list(item.items()))) for item in self.inputs)
        self.assertEqual(compute(*reversed_inputs), self.rows)
        self.assertEqual(self.inputs, before)


if __name__ == "__main__":
    unittest.main()
