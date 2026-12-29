from collections import Counter
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from evidence import reconstruct
from run import BASE, _price_groups, compute, controlled_probes, index, load, queue_rows, stats, versions
from settlement import OUTSIDE, UNKNOWN, InvalidInput, row_key


class DividendLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.loaded = load(ROOT)
        cls.ledger, cls.dates, cls.units, cls.evidence = compute(*cls.loaded)
        cls.ledger_by = {(r["date"], r["symbol"]): r for r in cls.ledger}
        cls.dates_by = {(r["date"], r["symbol"]): r for r in cls.dates}
        cls.units_by = {(r["date"], r["symbol"]): r for r in cls.units}

    def event_inputs(self, day, symbol):
        row = self.ledger_by[day, symbol]
        key = row_key(row)
        priority, _, _, _, terms, calendars = self.loaded
        return deepcopy(priority[key]), deepcopy(terms[key]), calendars[key[0]]

    def test_pinned_input_provenance(self):
        found = versions(ROOT)
        self.assertEqual((found["base_commit"], len(found["sha256"])), (BASE, 14))

    def test_nominal_counts_and_identity(self):
        summary = stats(self.ledger, self.units)
        self.assertEqual((summary["n"], summary["nominal"], summary["nominal_new"],
                          summary["previously_unresolved_keys"]), (20, 17, 13, 16))
        self.assertEqual(summary["nominal_new_identity"], {"SYMBOL_ONLY": 10, "CUSIP_MATCH": 3})
        self.assertEqual((summary["evidence_rows"], summary["same_source_audit_rows"]), (31, 10))
        self.assertEqual(summary["conditional_payment_scope"], {"IN_WINDOW": 12, OUTSIDE: 5})
        self.assertTrue(all(r["actual_payment_date"] == r["actual_cash_availability"]
                            == r["publication_as_of_signal"] == UNKNOWN for r in self.ledger))

    def test_old_r86_rates_stay_separate(self):
        rows = [r for r in self.ledger if r["r86_rate_usd"] is not None]
        self.assertEqual({r["symbol"]: r["model_rate_usd"] for r in rows},
                         {"PEP": Fraction("1.075"), "PPL": Fraction(".415"),
                          "WMT": Fraction(".55"), "MDLZ": Fraction(".35")})
        self.assertTrue(all(r["pay"] == OUTSIDE and r["amount_basis"] == "R86_CONDITIONAL" for r in rows))

    def test_mixed_fields_are_date_hints_only_and_missing_o_stays_unknown(self):
        for day, symbol in (("2021-03-12", "MRK"), ("2021-04-08", "T")):
            row = self.ledger_by[day, symbol]
            self.assertEqual((row["model_rate_usd"], row["status"], row["payment_basis"],
                              row["calendar_match"]), (None, UNKNOWN, "HINT_ONLY", "MATCH"))
        o = self.ledger_by["2021-04-30", "O"]
        self.assertEqual((o["model_rate_usd"], o["record"], o["pay"], o["r87_provider_pay_hint"]),
                         (None, "", "", "2021-05-14"))
        self.assertIn("NO_DATED_TERMS", o["unresolved"])

    def test_distinct_o_documents_are_one_issuer_basis(self):
        row = self.ledger_by["2021-05-28", "O"]
        self.assertEqual((row["model_rate_usd"], row["identity"], row["issuer_amount_documents"],
                          row["issuer_amount_origin_groups"]), (Fraction(".235"), "CUSIP_MATCH", 2, 1))
        matching = [r for r in self.evidence if row_key(r) == row_key(row)]
        self.assertEqual(len({r["source_url"] for r in matching}), 2)
        self.assertEqual({r["origin_group"] for r in matching}, {"ISSUER:O"})

    def test_etr_tax_hint_and_gross_nominal_are_separate(self):
        tax = self.ledger_by["2019-02-13", "ETR"]
        self.assertEqual((tax["model_rate_usd"], tax["source_amount_usd"], tax["hint_raw_values"],
                          tax["tax_character"], tax["issuer_amount_documents"], tax["document_urls"]),
                         (Fraction(".91"), Fraction(".91"), ".91", "NON_DIVIDEND_DISTRIBUTION_INDICATED", 1, 2))
        later = self.ledger_by["2019-11-06", "ETR"]
        self.assertEqual((later["model_rate_usd"], later["tax_character"]), (Fraction(".93"), UNKNOWN))

    def test_dte_uses_reconciled_rate_not_adjusted_source_rate(self):
        row = self.ledger_by["2019-12-13", "DTE"]
        self.assertEqual((row["model_rate_usd"], row["source_amount_usd"], row["pay"], row["amount_basis"]),
                         (Fraction("1.0125"), Fraction(".8615"), OUTSIDE,
                          "nominal_reconciled_from_contemporaneous_filing"))

    def test_october_t_skips_trading_day_without_settlement(self):
        row = self.dates_by["2021-10-07", "T"]
        self.assertEqual((row["record"], row["previous_eligible_trade"], row["previous_first_settlement"],
                          row["previous_t2"]), ("2021-10-11", "2021-10-06", "2021-10-07", "2021-10-08"))
        self.assertEqual((row["first_late_trade"], row["late_first_settlement"], row["late_t2"],
                          row["naive_previous_trade"], row["trading_nonsettlement_dates"]),
                         ("2021-10-07", "2021-10-08", "2021-10-12", "2021-10-08", "2021-10-11"))
        self.assertEqual((row["calendar_match"], row["naive_match"]), ("MATCH", "CONFLICT"))

    def test_o_calendar_holiday_and_next_month_have_distinct_terms(self):
        may = self.dates_by["2021-05-28", "O"]
        june = self.dates_by["2021-06-30", "O"]
        self.assertEqual((may["record"], may["previous_t2"], may["late_t2"]),
                         ("2021-06-01", "2021-06-01", "2021-06-02"))
        self.assertIn("2021-05-31", may["nontrading_dates"])
        self.assertEqual((june["record"], june["previous_t2"], june["late_t2"]),
                         ("2021-07-01", "2021-07-01", "2021-07-02"))
        self.assertEqual(self.ledger_by["2021-06-30", "O"]["model_rate_usd"], Fraction(".2355"))
        self.assertEqual(may["ex_basis"], "RECORD_T2_IMPLIED")

    def test_final_settlement_is_outside_without_invented_date(self):
        mdlz = self.dates_by["2021-12-30", "MDLZ"]
        self.assertEqual((mdlz["previous_eligible_trade"], mdlz["previous_t2"], mdlz["first_late_trade"],
                          mdlz["late_first_settlement"], mdlz["late_t2"], mdlz["calendar_match"]),
                         ("2021-12-29", "2021-12-31", "2021-12-30", "2021-12-31", OUTSIDE, "MATCH"))

    def test_calendar_all_19_known_match_and_one_naive_mismatch(self):
        self.assertEqual(Counter(row["calendar_match"] for row in self.dates), {"MATCH": 19, UNKNOWN: 1})
        self.assertEqual(Counter(row["naive_match"] for row in self.dates),
                         {"MATCH": 18, "CONFLICT": 1, UNKNOWN: 1})

    def test_direct_and_t2_conflict_stops_without_a_rate_from_neighbor(self):
        probes = {row["case"]: row for row in controlled_probes(self.loaded[-1]["2021"])}
        direct = probes["DIRECT_DATE_CONFLICTS_WITH_T2"]
        self.assertEqual((direct["date"], direct["first_late_trade"], direct["status"], direct["calendar_match"],
                          direct["model_rate_usd"]), ("2021-10-07", "2021-10-08", "STOP", "CONFLICT", None))
        self.assertEqual(probes["R86_NOMINAL_CONFLICT"]["status"], UNKNOWN)
        self.assertEqual(probes["FULL_CUSIP_CONFLICT"]["status"], "STOP")

    def test_audit_same_source_and_dates_are_required(self):
        priority, rows, cal = self.event_inputs("2019-02-27", "NEE")
        issuer = next(row for row in rows if row["group"] == "issuer")
        audit = next(row for row in rows if row["group"] == "audit")
        for changed in ([], [{**audit, "record": "2019-02-27"}],
                        [{**audit, "amount_usd": "1.2499"}], [{**audit, "source_url": "SYNTHETIC_OTHER"}],
                        [{**audit, "usable": "False"}]):
            result = reconstruct(priority, [issuer, *changed], cal)
            self.assertIsNone(result["model_rate_usd"])
            self.assertEqual(result["status"], "STOP")

    def test_two_different_issuer_nominals_are_not_averaged(self):
        priority, rows, cal = self.event_inputs("2021-05-28", "O")
        rows[0]["amount_usd"] = "0.2349"
        result = reconstruct(priority, rows, cal)
        self.assertEqual((result["status"], result["model_rate_usd"]), ("STOP", None))
        self.assertIn("ISSUER_AMOUNT_CONFLICT", result["observed_conflicts"])

    def test_exchange_alone_does_not_create_new_issuer_nominal(self):
        priority, rows, cal = self.event_inputs("2021-12-02", "PEP")
        priority["rate_usd"] = ""
        result = reconstruct(priority, rows, cal)
        self.assertIsNone(result["model_rate_usd"])
        self.assertEqual(result["status"], UNKNOWN)

    def test_r87_two_series_monetary_screen(self):
        summary = stats(self.ledger, self.units)
        self.assertEqual(summary["raw_screen"], {"ACCEPTS_NONNOMINAL": 12, "ACCEPTS_NOMINAL": 4,
                                                 "UNVALIDATED_AGREEMENT": 3, "REJECTS_NOMINAL_REFERENCE": 1})
        self.assertEqual(summary["scaled_vs_nominal"], {"MATCH": 16, "CONFLICT": 1, UNKNOWN: 3})
        wmt = self.units_by["2021-12-09", "WMT"]
        self.assertEqual((wmt["raw_agreement_screen"], wmt["provider_scaled_rate_usd"]),
                         ("REJECTS_NOMINAL_REFERENCE", Fraction(".183333") * Fraction("2.999999909109471")))
        t = self.units_by["2021-10-07", "T"]
        self.assertEqual(t["r87_scaled_screen_of_nominal_reference"], "REJECTS_NOMINAL_REFERENCE")

    def test_nee_100_share_example_and_pct(self):
        row = self.units_by["2019-05-31", "NEE"]
        self.assertEqual((row["model_right_100_usd"], row["independent_right_100_usd"],
                          row["independent_minus_nominal_100_usd"], row["independent_error_pct_of_nominal"]),
                         (125, Fraction("31.25"), Fraction("-93.75"), -75))
        self.assertEqual((row["candidate_plus_model_right_100_change_usd"],
                          row["candidate_plus_secondary_right_100_change_usd"]), (52, Fraction("-41.75")))

    def test_queue_and_price_denominators(self):
        queue = queue_rows(self.ledger)
        self.assertEqual(len(queue), 13)
        fallback = next(r for r in queue if (r["date"], r["symbol"]) == ("2021-04-30", "O"))
        self.assertEqual((fallback["pay_hint"], fallback["pay_hint_origin"]),
                         ("2021-05-14", "R87_PROVIDER_PROJECTION"))
        groups = _price_groups(self.ledger, self.units)
        self.assertEqual({name: (g["n"], g["nominal"]) for name, g in groups.items()},
                         {"R86_CONDITIONAL_CLOSE": (4, 4), "R87_CTA_PAIR": (7, 7),
                          "NO_R86_CLOSE_OR_R87_CTA_PAIR": (9, 6)})

    def test_duplicate_keys_and_event_outside_signal_stop(self):
        priority, rows, cal = self.event_inputs("2021-05-28", "O")
        with self.assertRaisesRegex(InvalidInput, "DUPLICATE_KEY"):
            index([priority, priority.copy()], "priority")
        with self.assertRaisesRegex(InvalidInput, "SIGNAL_CALENDAR_MISMATCH"):
            reconstruct({**priority, "signal": "2021-05-28"}, rows, cal)

    def test_result_ignores_input_order_without_modifying_input(self):
        priority, joint, events, links, terms, calendars = self.loaded
        before = deepcopy(terms)
        inputs = ({key: list(reversed(rows)) for key, rows in reversed(list(terms.items()))})
        self.assertEqual(compute(dict(reversed(list(priority.items()))), joint, events, links, inputs, calendars),
                         (self.ledger, self.dates, self.units, self.evidence))
        self.assertEqual(terms, before)


if __name__ == "__main__":
    unittest.main()
