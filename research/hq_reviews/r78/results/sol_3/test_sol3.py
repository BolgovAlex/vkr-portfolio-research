"""Авторские проверки поправок к стоимости и к парному сравнению."""

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
import importlib.util
from math import prod
from pathlib import Path
import sys
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r78_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


run = load_runner()
ROOT = Path(__file__).resolve().parents[5]


def balance(nav, rights=0, sales=0):
    return run.Balance(
        Fraction(nav), Fraction(0), Fraction(rights), Fraction(sales), Fraction(nav - rights - sales),
    )


def one_period(b0, b1, m0, m1):
    period = run.Period("2020", 1, "2020-01-02", "2020-01-03", 1)
    ledgers = {
        ("2020", "B"): {period.start: b0, period.end: b1},
        ("2020", "M"): {period.start: m0, period.end: m1},
        ("2020", "H"): {period.start: m0, period.end: m1},
    }
    return period, ledgers


class Formulas(unittest.TestCase):
    def test_exact_threshold_even_when_display_rounds_to_same_value(self):
        below = Fraction(1_000_415, 1_000_000)
        above = Fraction(1_000_416, 1_000_000)
        self.assertFalse(run.threshold_hit(below))
        self.assertTrue(run.threshold_hit(above))
        self.assertLess(run.log_bp(above), Decimal("4.16"))
        self.assertTrue(run.threshold_hit(Fraction(201, 200), periods=12))

    def test_equal_adjustment_factors_cancel_with_nonzero_edges(self):
        period, ledgers = one_period(balance(100, 10), balance(200, 20), balance(100, 5), balance(120, 6))
        row = run.compare_period(period, "B", "M", "rights", ledgers)
        self.assertEqual(row["left_factor"], Fraction(19, 18))
        self.assertEqual(row["right_factor"], Fraction(18, 19))
        self.assertEqual(row["ratio"], row["original_ratio"])
        self.assertEqual(row["sign_transition"], "SAME")

    def test_adjusted_log_ratio_can_land_exactly_at_zero(self):
        period, ledgers = one_period(balance(100), balance(110, 10), balance(100), balance(100))
        adjustment = run.compare_period(period, "B", "M", "rights", ledgers)
        self.assertEqual(adjustment["original_ratio"], Fraction(11, 10))
        self.assertEqual(adjustment["ratio"], 1)
        self.assertFalse(adjustment["reversal"])
        self.assertEqual(adjustment["sign"], 0)
        self.assertEqual(adjustment["threshold_transition"], "DOWN")
        self.assertEqual(len(run.summarize_group([adjustment])["to_zero"]), 1)

    def test_combined_exclusion_can_stop_without_blocking_others(self):
        period, ledgers = one_period(balance(100), balance(100, 30, 70), balance(100), balance(100))
        for variant in ("original", "rights", "sales"):
            self.assertEqual(run.compare_period(period, "B", "M", variant, ledgers)["status"], "OK")
        result = run.compare_period(period, "B", "M", "both", ledgers)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["reason"], "nonpositive_adjusted_nav:2020/B/2020-01-03")

    def test_missing_component_propagates_only_to_dependent_variants(self):
        missing = replace(balance(100), rights=None)
        period, ledgers = one_period(balance(100), missing, balance(100), balance(100))
        self.assertEqual(run.compare_period(period, "B", "M", "sales", ledgers)["status"], "OK")
        self.assertEqual(run.compare_period(period, "B", "M", "rights", ledgers)["status"], "UNKNOWN")
        self.assertEqual(run.compare_period(period, "B", "M", "both", ledgers)["status"], "UNKNOWN")

    def test_nonpositive_original_nav_stops_every_variant(self):
        period, ledgers = one_period(balance(100), balance(0), balance(100), balance(100))
        for variant in run.OMISSIONS:
            result = run.compare_period(period, "B", "M", variant, ledgers)
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(result["reason"], "nonpositive_nav:2020/B/2020-01-03")

    def test_component_zero_means_no_interaction_at_an_endpoint(self):
        period, ledgers = one_period(balance(100, 10), balance(100, sales=20), balance(100), balance(100))
        variants = {
            variant: run.compare_period(period, "B", "M", variant, ledgers) for variant in run.OMISSIONS
        }
        result = run.interaction(variants)
        self.assertEqual(result["factor"], "1")
        self.assertEqual(result["left_bp"], "0.000000000000")
        self.assertEqual(result["right_bp"], "0.000000000000")


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.periods, cls.ledgers, cls.versions = run.load_inputs(ROOT)
        cls.summary, cls.rows = run.analyze(cls.periods, cls.ledgers)

    def test_input_scope_and_calendar(self):
        self.assertEqual(self.versions["base_commit"], run.BASE_SHA)
        self.assertEqual(set(self.versions["sha256"]), {
            (run.R78 / "role.sha256").as_posix(), run.DAILY.as_posix(), run.PERIODS.as_posix(),
        })
        self.assertEqual(len(self.rows), 33 * 3 * 4)
        self.assertEqual(len(self.summary["blocked_intervals"]), 0)
        self.assertEqual(
            [sum(p.sessions for p in self.periods.values() if p.year == year) for year in run.YEARS],
            [231, 231, 230],
        )
        self.assertNotEqual(
            self.ledgers["2019", "B"]["2019-12-31"].nav, self.ledgers["2020", "B"]["2019-12-31"].nav,
        )

    def test_equal_weight_change_crosses_zero_but_not_s01(self):
        paired = self.summary["equal_weight_starts"]["B-M"]
        self.assertEqual(paired["original"]["mean_bp"], "-0.289377183317")
        self.assertEqual(paired["rights"]["mean_bp"], "0.564208329556")
        self.assertEqual((paired["original"]["mean_sign"], paired["rights"]["mean_sign"]), (-1, 1))
        for variant in ("original", "rights"):
            self.assertFalse(paired[variant]["mean_at_or_above_threshold"])
            self.assertEqual(paired[variant]["known_positive"], 17)
            self.assertEqual(paired[variant]["known_at_or_above_threshold"], 17)

    def test_sales_reversals_and_threshold_crossings_on_both_boundaries(self):
        sales = [self.summary["yearly"][year]["B-M"]["sales"] for year in run.YEARS]
        self.assertEqual([len(group["strict_reversals"]) for group in sales], [6, 7, 9])
        self.assertEqual([len(group["threshold_up"]) for group in sales], [3, 2, 5])
        self.assertEqual([len(group["threshold_down"]) for group in sales], [3, 5, 4])
        self.assertEqual(self.summary["equal_weight_starts"]["B-M"]["sales"]["known_positive"], 15)

    def test_rights_crossings_are_retained_even_when_primary_pair_is_stable(self):
        bh_2019 = self.summary["yearly"]["2019"]["B-H"]["rights"]
        bh_2021 = self.summary["yearly"]["2021"]["B-H"]["rights"]
        hm_2020 = self.summary["yearly"]["2020"]["H-M"]["rights"]
        self.assertEqual([row["i"] for row in bh_2019["threshold_down"]], [8])
        self.assertEqual([row["i"] for row in bh_2021["threshold_up"]], [5])
        self.assertEqual([row["i"] for row in bh_2021["strict_reversals"]], [5])
        self.assertEqual([row["i"] for row in hm_2020["strict_reversals"]], [9])
        for year in run.YEARS:
            group = self.summary["yearly"][year]["B-M"]["rights"]
            self.assertEqual(group["strict_reversals"], [])
            self.assertEqual(group["threshold_up"], [])
            self.assertEqual(group["threshold_down"], [])
            self.assertEqual(group["total_correction_zero"], 0)

    def test_exact_telescoping_by_book_and_pair(self):
        for year in run.YEARS:
            group = self.summary["yearly"][year]["B-M"]["rights"]
            correction = group["cancellation"]
            with self.subTest(year=year):
                self.assertEqual(correction["interior_boundaries_cancelled"], 10)
                self.assertEqual(group["mean_correction_bp"], correction["mean_bp"])
                b_end = self.ledgers[year, "B"][correction["last"]]
                m_end = self.ledgers[year, "M"][correction["last"]]
                first_b = self.ledgers[year, "B"][correction["first"]]
                first_m = self.ledgers[year, "M"][correction["first"]]
                expected = ((b_end.nav - b_end.rights) / b_end.nav) / ((m_end.nav - m_end.rights) / m_end.nav)
                expected *= ((first_m.nav - first_m.rights) / first_m.nav) / ((first_b.nav - first_b.rights) / first_b.nav)
                self.assertEqual(Fraction(correction["correction_factor"]), expected)

    def test_most_sensitive_interactions_are_exact_and_nonzero(self):
        matches = self.summary["most_sensitive_B-M"]
        self.assertEqual([row["i"] for row in matches], [1, 11, 7])
        self.assertEqual(
            [row["interaction"]["bp"] for row in matches],
            ["-12.284661154728", "-10.093094795060", "-10.700343246887"],
        )
        for case in matches:
            subset = [
                row for row in self.rows
                if row["pair"] == "B-M" and row["i"] == case["i"] and row["year"] == case["year"]
            ]
            by_variant = {row["variant"]: row for row in subset}
            separate = prod(
                by_variant[variant]["left_factor"] * by_variant[variant]["right_factor"] for variant in ("rights", "sales")
            )
            joint = by_variant["both"]["left_factor"] * by_variant["both"]["right_factor"]
            self.assertEqual(Fraction(case["interaction"]["factor"]), joint / separate)

    def test_endpoint_shares_use_the_original_nav_on_each_side(self):
        data = {(x["year"], x["model"], x["date"]): x for x in run.endpoint_rows(self.periods, self.ledgers)}
        self.assertEqual(len(data), 108)
        self.assertEqual(data["2019", "B", "2019-01-02"]["unsettled_sales_share_bp"], 0)
        self.assertEqual(
            data["2019", "B", "2019-02-01"]["unsettled_sales_share_bp"],
            Fraction(62_072_042_799, 104_039_286_749) * 10_000,
        )

    def test_an_interior_missing_day_blocks_only_the_affected_period(self):
        first = self.periods["2020", 1]
        altered = dict(self.ledgers)
        m = dict(altered["2020", "M"])
        inside = next(day for day in m if first.start < day < first.end)
        del m[inside]
        altered["2020", "M"] = m
        summary, rows = run.analyze(self.periods, altered)
        affected = [row for row in rows if row["year"] == "2020" and row["i"] == 1]
        self.assertTrue(all(row["status"] == "UNKNOWN" and row["reason"] == "missing_daily_dates:M" for row in affected))
        annual = summary["yearly"]["2020"]["B-M"]["both"]
        self.assertEqual(annual["known_intervals"], 10)
        self.assertIsNone(annual["mean_bp"])
        self.assertEqual(summary["equal_weight_starts"]["B-M"]["both"]["status"], "UNKNOWN")
        self.assertEqual(summary["yearly"]["2021"]["B-M"]["both"]["status"], "OK")

    def test_nonmatching_interior_dates_with_equal_counts_are_detected(self):
        period = run.Period("2020", 1, "2020-01-02", "2020-01-07", 2)
        keys = (
            ("B", "2020-01-03"), ("H", "2020-01-03"), ("M", "2020-01-06"),
        )
        daily = {
            ("2020", model): {day: balance(100) for day in (period.start, between, period.end)}
            for model, between in keys
        }
        with self.assertRaisesRegex(run.EvidenceIssue, "nonaligned_daily_dates:M"):
            run.require_window(period, daily)

    def test_disconnected_intervals_do_not_produce_a_mean(self):
        pieces = [
            row for row in self.rows if row["year"] == "2019" and row["pair"] == "B-M"
            and row["variant"] == "rights" and row["i"] in (1, 3)
        ]
        result = run.summarize_year(pieces)
        self.assertEqual(result["status"], "STOP")
        self.assertIsNone(result["mean_bp"])
        self.assertEqual(result["cancellation"]["reason"], "disconnected_intervals")


if __name__ == "__main__":
    unittest.main(verbosity=2)
