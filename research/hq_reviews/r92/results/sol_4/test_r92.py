import unittest
from collections import Counter
from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path

from analysis import summarize
from r92_sol4_limits import band_limit, nominal_fields, price_fields, signal_mark, weighted
from probes import collect
from run import make_summary, pair_rows, relation


class LimitTests(unittest.TestCase):
    def test_strict_band_rounds_towards_signal(self):
        for mark in (918, 936, 1000, 1126):
            with self.subTest(mark=mark):
                self.assertEqual(band_limit(mark, "buy") + band_limit(mark, "sell"), 2 * mark)
                step = band_limit(mark, "buy") - mark
                self.assertLessEqual(F(step, mark), F(1, 20))
                self.assertGreater(F(step + 1, mark), F(1, 20))

    def test_signal_and_close_use_distinct_denominators(self):
        fields = price_fields(918, 919, 963, "buy")
        self.assertEqual(fields["adverse_close_cents"], 1)
        self.assertEqual(fields["adverse_close_bp_from_signal"], str(F(10_000, 918)))
        self.assertEqual(fields["first_reject_limit_price_cents"], 964)
        self.assertEqual(fields["first_reject_bp_from_signal"], str(F(460_000, 918)))
        self.assertEqual(fields["additional_adverse_cents_from_close"], 45)
        self.assertEqual(fields["additional_adverse_bp_from_close"], str(F(450_000, 919)))

    def test_sale_and_already_refused(self):
        accepted = price_fields(923, 877, 877, "sell")
        self.assertEqual(accepted["additional_adverse_cents_from_close"], 1)
        self.assertEqual(accepted["additional_adverse_bp_from_close"], str(F(10_000, 877)))
        refusal = price_fields(923, 876, 877, "sell")
        self.assertEqual(refusal["additional_adverse_cents_from_close"], 0)
        self.assertEqual(refusal["additional_shift_status"], "ALREADY_REFUSED")
        no_price = price_fields(923, None, 877, "sell")
        self.assertEqual(no_price["additional_shift_status"], "UNKNOWN_CLOSE")
        self.assertIsNone(no_price["additional_adverse_cents_from_close"])
        self.assertEqual(price_fields(1, 1, 1, "sell")["additional_shift_status"], "NO_POSITIVE_REFUSAL_PRICE")

    def test_exact_weighted_arithmetic_and_fee_basis(self):
        rows = []
        for mark, close, qty in ((900, 902, 1), (1000, 999, 3)):
            row = {
                "side": "buy", "order_change": qty, "gross_micro": qty * close * 10_000,
                "fee_micro": qty * close * 3, **price_fields(mark, close, band_limit(mark, "buy"), "buy"),
            }
            rows.append(row | nominal_fields(row))
        group = weighted(rows)["buy"]
        self.assertEqual(F(group["weighted_adverse_close_bp_from_signal"]), F(-10_000, 3900))
        self.assertEqual(group["fee_bp_of_executed_nominal"], "3")
        self.assertEqual(weighted(rows)["sell"]["status"], "NO_ORDERS")

    def test_relation_uses_exact_fractions(self):
        self.assertEqual(relation(47, 48, str(F(470_000, 936)), str(F(480_000, 956))), "STRICT_REVERSAL")
        self.assertEqual(relation(1, 1, str(F(10_000, 918)), str(F(10_000, 936))), "CENT_TIE_BROKEN")
        self.assertEqual(relation(None, 1, None, "1"), "UNKNOWN")

    def test_synthetic_ids_and_signal_index(self):
        self.assertEqual(signal_mark("CUSIP.ZZ0000001", 0), 918)
        self.assertEqual(signal_mark("CUSIP.ZZ0000001", 1), 919)
        with self.assertRaises(ValueError):
            signal_mark("OUTSIDE", 0)
        with self.assertRaises(ValueError):
            signal_mark("CUSIP.ZZ0000001", True)


class ProjectionTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[5]

    @classmethod
    def setUpClass(cls):
        cls.probes, cls.marks, cls.paths = collect(cls.ROOT)
        cls.baseline = [row for row in cls.probes if row["variant"] == "BASELINE"]

    def test_coverage_of_all_active_sides_and_exact_tick(self):
        self.assertEqual(len(self.marks), 24)
        self.assertEqual(sum(r["known_signal_marks"] for r in self.marks), 406)
        self.assertEqual(len(self.probes), 2392)
        self.assertEqual(Counter(r["side"] for r in self.baseline if not r["required_exit"]), {"buy": 384, "sell": 384})
        self.assertTrue(all(r["close_cents"] == r["limit_cents"] and r["filled"] == r["order_change"]
                            for r in self.probes if r["variant"] == "TOUCH"))
        self.assertTrue(all(r["filled"] == 0 and r["fee_micro"] == 0 and r["release"] is None
                            for r in self.probes if r["variant"] == "FIRST_REJECT"))

    def test_initial_empty_book_gate_is_preserved(self):
        anchor = [row for row in self.probes if row["scope"] == "LIMIT_ONLY_INITIAL_SALE"]
        self.assertEqual(len(anchor), 96)
        self.assertTrue(all((r["adapter_status"], r["issue_reason"], r["held"], r["confirmed_model_fill"]) ==
                            ("STOP", "INVALID_INITIAL_ACCOUNT", 100, False) for r in anchor))

    def test_required_exit_rejection_and_technical_missing_are_distinct(self):
        rejected = [r for r in self.probes if r["blocks_next_decision"] is True]
        self.assertEqual(len(rejected), 22)
        self.assertEqual(Counter(r["next_decision_status"] for r in rejected), {"STOP": 20, "OUTSIDE": 2})
        for row in rejected:
            self.assertEqual((row["status"], row["adapter_status"]), ("LIMIT_REJECT", "OK"))
            self.assertTrue(row["next_blocked_signal"])
            self.assertEqual(row["remaining_shares"], row["held"])
        missing = [r for r in self.probes if r["variant"] == "MISSING_CLOSE"]
        self.assertEqual(len(missing), 22)
        self.assertTrue(all((r["status"], r["issue_reason"], r["filled"], r["blocks_next_decision"]) ==
                            ("UNKNOWN", "CLOSE_PRICE_MISSING", None, None) for r in missing))

    def test_settlement_and_release_on_isolated_sale(self):
        case = next(r for r in self.baseline if r["year"] == "2019" and r["date"] == "2019-02-01"
                    and r["required_exit"])
        self.assertEqual((case["filled"], case["fee_micro"], case["settlement_date"], case["release"]),
                         (-47, 130002, "2019-02-05", "2019-02-06"))

    def test_pairs_have_unique_keys_and_exact_order_counts(self):
        pairs = list(pair_rows(self.baseline))
        self.assertEqual(len(pairs), 2880)
        self.assertEqual(len({(r["year"], r["signal"], r["left"], r["right"]) for r in pairs}), 2880)
        self.assertTrue(all(r["left"] < r["right"] for r in pairs))
        self.assertEqual(Counter(r["drift_relation"] for r in pairs), {"CENT_TIE_BROKEN": 1265, "SAME": 1615})
        self.assertEqual(sum(r["refusal_relation"] == "STRICT_REVERSAL" for r in pairs), 1372)

    def test_summary_extrema_are_exact(self):
        pairs = list(pair_rows(self.baseline))
        report = make_summary(self.ROOT, self.probes, self.marks, pairs, self.baseline, [])
        self.assertEqual(report["ranges"]["rounding_vs_500_bp"], {"minimum": "-9500/919", "maximum": "0"})
        self.assertEqual(report["ranges"]["first_reject_bp_from_signal"], {
            "minimum": "540000/1079", "maximum": "11750/23",
        })

    def test_summary_preserves_accepted_prefix_at_stop_and_unknown(self):
        for path in self.paths:
            with self.subTest(year=path["year"], status=path["status"]):
                result = summarize(path)
                self.assertEqual(result["status"], path["status"])
                self.assertEqual(result["transitions"], 1)
                self.assertEqual(result["last_confirmed"], path["days"][0]["date"])
                self.assertEqual((result["gross_micro"], result["fees_micro"]), (919000000, 275700))
                (row,) = result["orders"]
                self.assertEqual(row["first_refusal_bp"], str(F(450_000, 919)))
                self.assertEqual(row["first_reject_bp_from_signal"], str(F(460_000, 918)))
                self.assertEqual(row["signal_mark_basis"], "R92_PLAN_DATED_RULE")
                self.assertEqual(result["signal_weighted"]["buy"]["fee_bp_of_executed_nominal"], "3")
                self.assertEqual(result["issues"], path["issues"])

    def test_rejects_bad_fee_and_keeps_initial_prefix(self):
        path = deepcopy(self.paths[0])
        path["days"][0]["close"]["fills"][0]["fee_micro"] += 1
        result = summarize(path)
        self.assertEqual((result["status"], result["transitions"]), ("STOP", 0))
        self.assertEqual(result["orders"], [])
        self.assertEqual(result["last_confirmed"], path["initial"]["date"])


if __name__ == "__main__":
    unittest.main()
