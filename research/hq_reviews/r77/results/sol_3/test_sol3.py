"""Авторские проверки учета прав и кассы на закрепленных журналах."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
import importlib.util
from pathlib import Path
import sys
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r77_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


run = load_runner()
ROOT = Path(__file__).resolve().parents[5]


class SavedJournals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books, cls.exits, cls.versions = run.read_study(ROOT)
        cls.summary, cls.audit = run.summarize(cls.books, cls.exits)
        cls.stops = {(row["regime"], row["model"]): row for row in cls.summary["stops"]}

    def test_only_year_journals_hashed(self):
        names = set(self.versions["sha256"])
        journals = {path for path in names if path.endswith(".gz")}
        self.assertEqual(len(journals), 9)
        self.assertTrue(all("_year_" in path for path in journals))
        self.assertEqual(self.versions["base_commit"], run.BASE_SHA)

    def test_comparisons_end_within_each_common_window(self):
        rows = self.summary["comparisons"]
        self.assertEqual(
            [(row["regime"], row["date"], tuple(row["flows"])) for row in rows],
            [
                ("0", "2020-09-01", ("H", "B", "M")),
                ("1", "2020-08-03", ("H", "B", "M")),
                ("2", "2020-04-01", ("H", "B", "M")),
                ("2", "2020-12-30", ("H", "B")),
            ],
        )
        self.assertEqual(rows[2]["flows"]["M"], {
            "earned_micro": 344_330_000, "paid_micro": 266_590_000, "open_micro": 77_740_000,
        })

    def test_attribution_sums_and_cash_flow_identity(self):
        subjects = self.summary["comparisons"]
        expected = (
            (-170_657_500, -138_390_000, -32_267_500),
            (-216_937_500, -119_577_500, -97_360_000),
            (-131_685_000, -144_280_000, 12_595_000),
            (-321_120_000, -183_565_000, -137_555_000),
        )
        fields = [f"delta_{field}" for field in run.FLOW_FIELDS]
        for subject, values in zip(subjects, expected, strict=True):
            with self.subTest(subject=(subject["regime"], subject["date"])):
                self.assertEqual(tuple(subject["B_minus_H"][field] for field in fields), values)
                for category in subject["by_category"].values():
                    self.assertEqual(category[fields[0]] - category[fields[1]], category[fields[2]])
                for field in fields:
                    self.assertEqual(
                        sum(row[field] for row in subject["by_category"].values()),
                        subject["B_minus_H"][field],
                    )

    def test_full_attribution_distinguishes_common_quantities_and_one_sided_holdings(self):
        groups = self.summary["comparisons"][-1]["by_category"]
        self.assertEqual(groups["common"]["delta_earned_micro"], 276_417_500)
        self.assertEqual(groups["B_only"]["delta_earned_micro"], 324_887_500)
        self.assertEqual(groups["H_only"]["delta_earned_micro"], -922_425_000)
        self.assertEqual(groups["common"]["delta_open_micro"], 0)
        self.assertEqual(groups["H_only"]["delta_open_micro"], -137_555_000)
        self.assertEqual(groups["H_only"]["delta_open_bp"], "-27511/2000")

    def test_largest_events_are_ranked_by_magnitude_and_keep_signs(self):
        full = self.summary["comparisons"][-1]
        self.assertEqual(
            [(row["security_id"], row["origin"], row["delta_earned_micro"]) for row in full["top_earned"]],
            [
                ("CUSIP.375558103", "2020-12-14", -117_640_000),
                ("CUSIP.717081103", "2020-05-07", 84_740_000),
                ("CUSIP.92343V104", "2020-01-09", -78_720_000),
            ],
        )
        self.assertEqual(full["top_open"][0]["delta_open_micro"], -75_400_000)

    def test_unregistered_counterpart_is_supported_by_zero_prior_shares(self):
        event = run.attribute_event(
            self.books["0", "B"], self.books["0", "H"], ("CUSIP.58933Y105", "2020-06-12"), "2020-09-01",
        )
        self.assertEqual(event["category"], "B_only")
        self.assertEqual(event["B"]["pre_close_shares"], 123)
        self.assertFalse(event["H"]["recorded"])
        self.assertEqual(event["H"]["pre_close_shares"], 0)
        self.assertEqual(event["micro_per_share"], "610000")

    def test_accrual_uses_prior_position_even_when_stock_was_sold(self):
        h = self.books["0", "H"]
        key = ("CUSIP.205887102", "2020-08-03")
        row = run.event_side(h, key, "2020-09-01")
        self.assertEqual((row["pre_close_shares"], row["post_close_shares"]), (267, 0))
        self.assertEqual((row["earned_micro"], row["open_micro"]), (56_737_500, 56_737_500))

    def test_cutoff_does_not_use_later_payment(self):
        h = self.books["2", "H"]
        key = ("CUSIP.494368103", "2020-03-05")
        early = run.event_side(h, key, "2020-04-01")
        later = run.event_side(h, key, "2020-12-30")
        self.assertEqual(early["planned"], "2020-04-02")
        self.assertIsNone(early["conditional_posting_date"])
        self.assertEqual(early["open_micro"], 33_170_000)
        self.assertEqual(later["conditional_posting_date"], "2020-04-02")
        self.assertEqual((later["open_micro"], later["paid_micro"]), (0, 33_170_000))

    def test_planned_date_and_conditional_posting_are_distinct(self):
        h = self.books["2", "H"]
        key = ("CUSIP.337932107", "2020-02-06")
        side = run.event_side(h, key, "2020-04-01")
        self.assertEqual((side["planned"], side["conditional_posting_date"]), ("2020-03-01", "2020-03-02"))
        self.assertEqual(side["paid_micro"], 67_860_000)

    def test_seven_stop_balances_no_proceeds_from_refused_sales(self):
        counts = self.summary["stop_counts"]
        self.assertEqual((counts["paths"], counts["refusals"], counts["new_proceeds_micro_from_refused_sales"]), (7, 13, 0))
        for stop in self.stops.values():
            with self.subTest(regime=stop["regime"], model=stop["model"]):
                account = stop["values"]
                self.assertEqual(sum(account[field] for field in (
                    "stock_micro", "cash_micro", "unsettled_micro", "rights_micro",
                )), account["nav_micro"])
                self.assertEqual(stop["continuation"], "STOP")
                self.assertEqual(stop["terminal_status"], "UNKNOWN")
                self.assertIsNone(stop["terminal_micro"])
                for row in stop["refused"]:
                    self.assertEqual((row["trade_cash_micro"], row["new_unsettled_micro"], row["fee_micro"]), (0, 0, 0))
                    self.assertGreater(row["retained_micro"], 0)

    def test_unsettled_receivable_comes_from_a_different_executed_sale(self):
        h = self.stops["0", "H"]
        self.assertEqual(h["values"], {
            "stock_micro": 75_606_120_000, "cash_micro": 4_099_912_605, "unsettled_micro": 9_222_032_560,
            "rights_micro": 107_007_500, "nav_micro": 89_035_072_665,
        })
        received, = h["executed_sales"]
        self.assertEqual(
            (received["security_id"], received["release"], received["amount_micro"]),
            ("CUSIP.931142103", "2020-09-04", 9_222_032_560),
        )
        self.assertNotIn(received["security_id"], {row["security_id"] for row in h["refused"]})
        self.assertEqual(h["cash_bridge"]["conditional_payments_micro"], 23_402_500)

    def test_positive_and_zero_accrual_rows_on_stop_dates(self):
        counts = self.summary["stop_counts"]
        self.assertEqual((
            counts["paths_with_positive_earned"], counts["paths_with_zero_only_earned"],
            counts["paths_with_no_earned_rows"], counts["refusals_with_same_issue_positive_earned"],
        ), (2, 1, 4, 2))
        for model, amount in (("H", 52_487_500), ("M", 57_800_000)):
            stop = self.stops["1", model]
            accrued, = stop["positive_earned"]
            self.assertEqual((accrued["security_id"], accrued["amount_micro"]), ("CUSIP.205887102", amount))
            self.assertTrue(any(row["same_issue_earned_micro"] == amount for row in stop["refused"]))
        self.assertEqual(self.stops["1", "B"]["recorded_earned_count"], 1)
        self.assertEqual(self.stops["1", "B"]["positive_earned"], [])

    def test_rejects_receivable_created_for_a_failed_sale(self):
        book = self.books["0", "B"]
        date = "2020-09-01"
        bad_close = deepcopy(book.closes[date])
        bad_close["unsettled"].append({
            "amount_micro": 1, "origin": date, "release": "2020-09-04", "security_id": "CUSIP.110122108",
        })
        bad_close["nav_micro"] += 1
        tampered = replace(book, closes={**book.closes, date: bad_close})
        exits = [row for row in self.exits if row["regime"] == "0" and row["model"] == "B"]
        with self.assertRaisesRegex(ValueError, "refused sale moved"):
            run.stop_account(tampered, exits)

    def test_terminal_comparison_keeps_all_planned_dates(self):
        terminal = self.summary["terminal_pair"]
        self.assertEqual(terminal["B"]["positive_open_rights"], [])
        self.assertEqual(terminal["B"]["open_rows_including_zero"], 13)
        self.assertEqual(
            [(row["origin"], row["planned"], row["amount_micro"]) for row in terminal["H"]["positive_open_rights"]],
            [
                ("2020-12-08", "2020-12-31", 16_480_000),
                ("2020-12-14", "2021-01-08", 75_400_000),
                ("2020-12-30", "2021-01-14", 45_675_000),
            ],
        )
        self.assertEqual(terminal["regime_weight"], "4/9")
        self.assertEqual(terminal["accrual_gap_micro"], 1_110_365_683)
        self.assertEqual(terminal["payment_only_gap_micro"], 1_247_920_683)
        self.assertEqual(terminal["payment_only_minus_accrual_micro"], 137_555_000)
        self.assertEqual(Fraction(terminal["payment_only_minus_accrual_bp"]), Fraction("13.7555"))

    def test_unknowns_remain_missing_annual_outcomes(self):
        rows = self.summary["paths"]
        known = {(row["regime"], row["model"]) for row in rows if row["terminal_micro"] is not None}
        self.assertEqual(known, {("2", "H"), ("2", "B")})
        self.assertEqual(self.summary["actual_evidence_checked_closes"], 1_518)
        self.assertEqual(self.summary["actual_spendability"], "UNKNOWN")
        self.assertEqual(self.summary["annual_risk"], "UNKNOWN")


class EventAttribution(unittest.TestCase):
    def test_mismatched_unit_rates_cannot_be_attributed_to_quantity(self):
        with self.assertRaisesRegex(ValueError, "different implied amounts per share"):
            run.classify_event(
                {"pre_close_shares": 10, "earned_micro": 220},
                {"pre_close_shares": 15, "earned_micro": 345},
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
