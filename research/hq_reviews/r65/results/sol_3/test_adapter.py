"""Авторские проверки начислений, двух альтернатив и минимальности исключений"""

import csv
import shutil
import tempfile
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from run import cash, horizon, pins

ANALYSIS = cash.ROOT / cash.HQ / "r65/analysis"
FIXED = cash.ROOT / cash.HQ / "r63/fixed"
U = cash.UNKNOWN


class PinnedPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cash.analyze(ANALYSIS, FIXED)
        cls.tables = cls.result["tables"]

    def test_pins_and_fixed_row_counts(self):
        self.assertEqual(len(pins(cash.ROOT)), 64)
        self.assertEqual((self.result["status"], self.result["issues"]), ("OK", []))
        q = self.result["summary"]
        self.assertEqual((q["decision_keys"], q["scoped_events"], q["calendar_events"], q["account_event_rows"],
                          q["dates"], q["book_months"], q["unknown_month_components"]), (224, 27, 33, 171, 83, 12, 6))
        self.assertEqual(len(self.result["rows"]), 12)
        self.assertEqual(len(self.tables["event_attribution"]), 99)
        self.assertTrue(all(r["actual_payment"] == "UNKNOWN" for r in self.tables["event_attribution"]))

    def test_daily_and_monthly_rights_bridges(self):
        checks = self.tables["daily_rights_check"]
        self.assertEqual((len(checks), {r["check"] for r in checks}), (252, {"OK"}))
        for r in checks:
            self.assertEqual(r["inferred_earned_micro"], r["saved_earned_micro"])
            self.assertEqual(r["opening_rights_micro"] + r["saved_earned_micro"] - r["saved_paid_micro"],
                             r["closing_rights_micro"])
        for r in self.tables["book_months"]:
            self.assertEqual(r["pay_rule_micro"], r["paid_from_earlier_month_micro"] + r["paid_from_same_month_micro"])
            self.assertEqual(r["pay_error_micro"], r["rights_at_open_micro"] - r["rights_at_close_micro"])
        self.assertEqual({r["model"]: r["rights_at_close_micro"] for r in self.tables["book_months"] if r["end"] == cash.END},
                         {"B": 110_575_000, "H": 201_735_000, "M": 175_972_500})

    def test_dte_components_cancel_without_assigning_a_rate(self):
        records = [r for r in self.tables["event_attribution"] if r["symbol"] in ("DTE", "T")]
        dte = {r["model"]: r for r in records if r["symbol"] == "DTE"}
        self.assertEqual({m: r["signal_shares"] for m, r in dte.items()}, {"B": 29, "H": 17, "M": 17})
        for r in dte.values():
            self.assertEqual((r["per_share_micro"], r["initial_micro"], r["target_micro"], r["initial_plus_target_micro"],
                              r["net_micro"], r["pretrade_shares"]), (U, U, U, 0, 0, 0))
        for r in records:
            if r["symbol"] == "T":
                self.assertEqual((r["origin"], r["per_share_micro"], r["pretrade_shares"], r["net_micro"]),
                                 ("2020-04-08", U, 0, 0))
        march = next(r for r in self.tables["book_months"] if (r["model"], r["signal"]) == ("B", "2020-02-28"))
        self.assertEqual(march["initial_plus_target_micro"], 136_350_000)

    def test_target_cash_cut_and_refusal_use_distinct_quantities(self):
        b = next(r for r in self.tables["event_attribution"] if (r["model"], r["symbol"]) == ("B", "AEE"))
        self.assertEqual((b["goal_shares"], b["submitted_change"], b["filled_change"]), (87, 79, 0))
        self.assertEqual((b["target_micro"], b["cash_cut_micro"], b["rejection_micro"], b["net_micro"]),
                         (43_065_000, -3_960_000, -39_105_000, 0))

    def test_both_recognition_errors_and_changed_signs(self):
        s = {r["model"]: r for r in self.tables["event_attribution"] if r["symbol"] == "SYY" and r["on_execution"]}
        self.assertEqual({m: (r["net_micro"], r["after_fill_error_micro"]) for m, r in s.items()},
                         {"B": (0, 0), "H": (0, 42_750_000), "M": (0, 40_500_000)})
        months = {(r["pair"], r["end"]): r for r in self.tables["pair_months"]}
        jan = months["H-M", "2020-01-31"]
        self.assertEqual((jan["accrued_micro"], jan["after_fill_rule_micro"]), (-1_850_000, 400_000))
        for date, original, paid in (("2020-03-31", 18_920_000, -58_650_000), ("2020-04-30", -83_397_500, 920_000)):
            row = months["B-M", date]
            self.assertEqual((row["accrued_micro"], row["pay_rule_micro"], row["pay_error_micro"]),
                             (original, paid, paid - original))

    def test_concentration_witness_and_minimum_for_all_three_pairs(self):
        results = {r["pair"]: r for r in self.tables["concentration"] if r["criterion"] == "STRICT_REVERSAL"}
        expected = {"B-M": (3, -203_077_500, 17_722_500), "B-H": (4, -253_830_000, 16_155_000),
                    "H-M": (2, 50_752_500, -3_387_500)}
        for pair, row in results.items():
            n, initial, changed = expected[pair]
            self.assertEqual((row["minimum_events"], row["initial_gap_micro"], row["gap_after_witness_micro"]), (n, initial, changed))
            self.assertLess(row["max_shift_with_one_fewer_micro"], abs(initial))
            chosen = [r for r in self.tables["concentration_witness"] if
                      (r["pair"], r["criterion"]) == (pair, "STRICT_REVERSAL")]
            self.assertEqual(len({(r["origin"], r["security_id"]) for r in chosen}), n)
            self.assertEqual(initial - sum(r["left_micro"] - r["right_micro"] for r in chosen), changed)

    def test_log_attribution_uses_saved_gains(self):
        spans = {r["pair"]: r for r in horizon(self.tables["pair_months"])}
        b = spans["B-M"]
        self.assertAlmostEqual(Decimal(b["total_log_gap_bp"]), Decimal("505.9616371388283865"), places=16)
        self.assertAlmostEqual(Decimal(b["accrued_log_bp"]), Decimal("-20.0090119928969240"), places=16)
        self.assertAlmostEqual(Decimal(b["pay_error_log_bp"]), Decimal("5.4881812576211033"), places=16)
        self.assertLess(abs(Decimal(b["total_log_gap_bp"]) - Decimal(spans["B-H"]["total_log_gap_bp"])
                            - Decimal(spans["H-M"]["total_log_gap_bp"])), Decimal("1e-23"))


class IncompleteInput(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.folder, self.fixed = base / "analysis", base / "fixed"
        self.folder.mkdir()
        for source in ("before.csv", "events.csv"):
            shutil.copyfile(ANALYSIS / source, self.folder / source)
        shutil.copytree(FIXED, self.fixed)

    def change(self, file, transform):
        with file.open(encoding="utf-8", newline="") as src:
            reader = csv.DictReader(src)
            fields, rows = reader.fieldnames, list(reader)
        with file.open("w", encoding="utf-8", newline="") as dest:
            writer = csv.DictWriter(dest, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(transform(rows))

    def test_missing_payment_preserves_earned_and_independent_concentration(self):
        self.change(self.fixed / "events.csv", lambda rows: [r for r in rows if
                    (r["model"], r["action"], r["date"], r["security_id"]) != ("B", "PAY_AFTER_TRADE", "2020-01-21", "CUSIP.256677105")])
        r = cash.analyze(self.folder, self.fixed)
        self.assertEqual(r["status"], U)
        self.assertEqual(r["issues"], [dict(status=U, key="B/2020-01-06/CUSIP.256677105", reason="DUE_PAYMENT_MISSING_FROM_LEDGER")])
        jan = next(v for v in r["tables"]["book_months"] if (v["model"], v["signal"]) == ("B", cash.START))
        self.assertEqual((jan["accrued_micro"], jan["pay_rule_micro"]), (93_020_000, U))
        bm = next(v for v in r["tables"]["concentration"] if (v["pair"], v["criterion"]) == ("B-M", "STRICT_REVERSAL"))
        self.assertEqual(bm["minimum_events"], 3)

    def test_missing_scoped_event_reports_precise_key(self):
        self.change(self.folder / "events.csv", lambda rows: [r for r in rows if r["security_id"] != "CUSIP.871829107"])
        r = cash.analyze(self.folder, self.fixed)
        self.assertEqual((r["status"], r["issues"][0]["key"], r["issues"][0]["reason"]),
                         (U, "2019-12-31/2020-01-02/CUSIP.871829107", "MISSING_SCOPED_EVENT"))
        self.assertEqual(len(r["rows"]), 12)

    def test_substituted_supported_rate_stops(self):
        self.change(self.folder / "events.csv", lambda rows: [dict(r, cash_per_share_usd="0.46")
                    if r["security_id"] == "CUSIP.871829107" else r for r in rows])
        r = cash.analyze(self.folder, self.fixed)
        self.assertEqual((r["status"], r["issues"][0]["key"], r["issues"][0]["reason"]),
                         ("STOP", "2020-01-02/CUSIP.871829107", "SCOPED_EVENT_TERMS_MISMATCH"))


class ExactCases(unittest.TestCase):
    def test_same_day_seller_and_zero_quantity_unknown_rates(self):
        sold = cash.decompose(100, 0, -100, -100, 500_000, True)
        self.assertEqual((sold["net_micro"], sold["after_fill_micro"]), (50_000_000, 0))
        later = cash.decompose(100, 0, -100, -100, U, False)
        self.assertEqual((later["initial_micro"], later["target_micro"], later["initial_plus_target_micro"], later["net_micro"]),
                         (U, U, 0, 0))

    def test_pair_common_unknown_rate_can_cancel(self):
        r = [dict(model=m, origin="2020-01-02", signal=cash.START, security_id="SYNTH", symbol="SYNTH",
                  pretrade_shares=10, after_trade_shares=10, filled_change=0, net_micro=U,
                  per_share_micro=U, on_execution=True) for m in "BHM"]
        self.assertTrue(all(row["gap_micro"] == 0 and row["left_micro"] == U for row in cash.pair_events(r)))
        rows = [dict(x, gap_micro=U) for x in cash.pair_events(r)]
        threshold, _ = cash.concentration(rows)
        self.assertEqual({t["status"] for t in threshold}, {U})

    def test_distinguishes_touch_and_strict_reversal(self):
        values = [6, 3, -3]
        rows = [dict(pair="B-M", origin=f"2020-01-0{i}", security_id=str(i), gap_micro=amount)
                for i, amount in enumerate(values, 1)]
        out, _ = cash.concentration(rows)
        touch, cross = out
        self.assertEqual((touch["minimum_events"], touch["gap_after_witness_micro"]), (1, 0))
        self.assertEqual((cross["minimum_events"], cross["gap_after_witness_micro"]), (2, -3))
        one, _ = cash.concentration(rows[:1])
        self.assertEqual((one[0]["status"], one[1]["status"]), ("PROVED", "IMPOSSIBLE"))

    def test_equal_factors_use_log_derivative(self):
        factor = Fraction(5, 4)
        scale, difference = cash.log_secant(factor, factor)
        self.assertEqual((scale, difference), (Decimal(8000), Decimal(0)))


if __name__ == "__main__":
    unittest.main()
