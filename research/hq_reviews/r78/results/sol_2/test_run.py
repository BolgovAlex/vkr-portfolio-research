"""Авторские проверки общего календаря, разложения и воспроизведения."""

import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from analysis import account_path, analyze, audit_chain, detail, effects, fixed
from inputs import DAILY, Issue, MODELS, Period, load, read_nav
from run import run


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.periods, cls.source, cls.hashes = load(REPO)
        cls.summary, cls.daily = analyze(cls.periods, cls.source)

    def test_exact_common_grid_and_each_right_close_once(self):
        self.assertEqual(len(self.periods), 33)
        self.assertEqual(len(self.daily), 692)
        self.assertEqual(self.summary["dates_with_exact_pair_identity"], 692)
        self.assertEqual(self.summary["pair_interval_status_counts"], {"OK": 99, "STOP": 0, "UNKNOWN": 0})
        for year, transitions in (("2019", 231), ("2020", 231), ("2021", 230)):
            rows = [row for row in self.daily if row["year"] == year]
            self.assertEqual(len(rows), transitions)
            self.assertEqual(len({row["date"] for row in rows}), transitions)
            self.assertEqual(sum(row["end_execution_close"] for row in rows), 11)
            for row in rows:
                self.assertLess(row["start"], row["date"])
                self.assertLessEqual(row["date"], row["end"])
                self.assertEqual(row["pair_identity"], "EXACT")
                self.assertNotEqual(row["date"], year + "-12-31")

    def test_all_99_endpoint_logs_against_direct_formula(self):
        with localcontext() as ctx:
            ctx.prec = 130
            for period in self.periods:
                pairwise = effects(period, self.source)
                self.assertEqual(audit_chain(pairwise), period.sessions)
                for pair, effect in pairwise.items():
                    x, y = pair.split("-")
                    left, right = self.source[period.year, x], self.source[period.year, y]
                    ratio = left[period.end] * right[period.start] / (left[period.start] * right[period.end])
                    self.assertEqual(effect.ratio, ratio)
                    theoretical = 10_000 * (Decimal(ratio.numerator) / Decimal(ratio.denominator)).ln()
                    self.assertEqual(fixed(effect.total), fixed(Fraction(theoretical)))

    def test_precision_invariance_of_signs_shares_and_rankings(self):
        higher_summary, higher_daily = analyze(self.periods, self.source, precision=130)
        self.assertEqual(self.summary, higher_summary)
        self.assertEqual(self.daily, higher_daily)

    def test_sign_reversals_and_boundaries(self):
        findings = self.summary["sign_changes"]
        self.assertEqual(len(findings), 8)
        self.assertTrue(all(case["opposite_signs"] for case in findings))
        bm = [case for case in findings if case["pair"] == "B-M"]
        self.assertEqual(
            [(x["end"], x["before_last_bp"], x["last_day_bp"], x["d_bp"]) for x in bm],
            [
                ("2019-08-01", "-16.771251", "28.866710", "12.095459"),
                ("2020-02-03", "-2.157997", "70.260173", "68.102176"),
            ],
        )

    def test_largest_boundary_moves_use_same_day_in_each_pair(self):
        first, second = self.summary["two_largest_B_minus_M_last_day_shifts"]
        self.assertEqual([x["end"] for x in (first, second)], ["2020-06-01", "2020-09-01"])
        self.assertEqual(first["pairs"]["B-M"]["last_day_bp"], "-100.825405")
        self.assertEqual(second["pairs"]["B-M"]["last_day_bp"], "-75.672666")
        self.assertEqual(first["pairs"]["B-H"]["last_day_bp"], "-77.186824")
        self.assertEqual(second["pairs"]["H-M"]["last_day_bp"], "2.714155")

    def test_yearly_share_uses_totals_instead_of_mean_of_percentages(self):
        expected = {"2019": "6.508877", "2020": "8.292420", "2021": "5.019731"}
        for year, answer in expected.items():
            items = [effects(p, self.source)["B-M"] for p in self.periods if p.year == year]
            raw_share = sum(abs(e.contributions[-1]) for e in items) / sum(e.absolute for e in items)
            row = self.summary["yearly"][year]["B-M"]
            self.assertEqual(row["last_day_abs_share_pct"], answer)
            self.assertEqual(fixed(100 * raw_share), answer)

    def test_shared_missing_date_does_not_get_renormalized(self):
        altered = {key: values.copy() for key, values in self.source.items()}
        period = self.periods[0]
        day = next(day for day in altered["2019", "H"] if period.start < day < period.end)
        del altered["2019", "H"][day]
        summary, _ = analyze(self.periods, altered)
        year = summary["yearly"]["2019"]["B-M"]
        self.assertEqual((year["status"], year["periods"], year["observed_periods"]), ("UNKNOWN", 11, 10))
        self.assertNotIn("mean_d_bp", year)
        self.assertEqual(summary["two_largest_B_minus_M_last_day_shifts_status"], "UNKNOWN")
        self.assertEqual(summary["pair_interval_status_counts"], {"OK": 96, "STOP": 0, "UNKNOWN": 3})

    def test_minimal_inputs_byte_repeat_and_provenance(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.assertEqual(len(self.hashes), 3)
            for relative in self.hashes:
                item = path / relative
                item.parent.mkdir(parents=True, exist_ok=True)
                item.write_bytes((REPO / relative).read_bytes())
            first, second = path / "first", path / "second"
            run(path, first)
            run(path, second)
            f = {p.name: p.read_bytes() for p in first.iterdir()}
            self.assertEqual(f, {p.name: p.read_bytes() for p in second.iterdir()})
            chapter = f["section.md"].decode()
            self.assertIn(r"\sum_t a_t=d", chapter)
            self.assertFalse(any(ord(c) < 32 and c != "\n" for c in chapter))
            self.assertEqual(json.loads(f["summary.json"])["s01_at_10bp"], "UNKNOWN")
            figure = ElementTree.fromstring(f["boundaries.svg"])
            self.assertEqual(len(figure.findall("{http://www.w3.org/2000/svg}circle")), 68)
            self.assertEqual(len(list(csv.DictReader(f["intervals.csv"].decode().splitlines()))), 99)
            daily = path / DAILY
            daily.write_bytes(daily.read_bytes() + b"\n")
            refused = path / "bad"
            with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
                run(path, refused)
            self.assertFalse(refused.exists())


class BoundariesTests(unittest.TestCase):
    dates = ("2019-01-02", "2019-01-03", "2019-01-04")
    period = Period("2019", 1, dates[0], dates[-1], 2)

    def books(self, b, h, m):
        return {
            ("2019", key): {day: Fraction(value) for day, value in zip(self.dates, values, strict=True)}
            for key, values in zip(MODELS, (b, h, m), strict=True)
        }

    def test_one_fixed_coefficient_for_all_days(self):
        path = account_path((Fraction(100), Fraction(120), Fraction(110)))
        first, second = path.contributions
        self.assertEqual(path.gross, Fraction(11, 10))
        self.assertEqual(first, -2 * second)

    def test_equal_ends_keep_nonzero_intermediate_contributions(self):
        books = self.books((100, 120, 100), (200, 220, 200), (80, 80, 80))
        pairwise = effects(self.period, books)
        self.assertEqual(audit_chain(pairwise), 2)
        bm = pairwise["B-M"]
        self.assertEqual(bm.contributions, (2000, -2000))
        result = detail(bm)
        self.assertEqual((result["d_bp"], result["sign_full"], result["sign_before_last"]), ("0.000000", 0, 1))
        self.assertEqual(result["last_day_abs_share_pct"], "50.000000")
        self.assertEqual(result["largest_day"], self.dates[1])
        self.assertTrue(result["sign_differs"])
        self.assertFalse(result["opposite_signs"])

    def test_identical_relative_paths_give_null_absolute_shares(self):
        books = self.books((100, 110, 120), (200, 205, 210), (200, 220, 240))
        row = detail(effects(self.period, books)["B-M"])
        for field in ("last_day_abs_share_pct", "largest_day_abs_share_pct", "top3_days_abs_share_pct", "largest_day"):
            self.assertIsNone(row[field])
        self.assertEqual(row["top3_days"], [])
        self.assertEqual(row["abs_all_days_bp"], "0.000000")
        self.assertFalse(row["sign_differs"])

    def test_zero_endpoint_stops_only_dependent_pairs(self):
        books = self.books((100, 110, 120), (100, 30, 0), (200, 220, 240))
        pairwise = effects(self.period, books)
        self.assertEqual(detail(pairwise["B-M"])["status"], "OK")
        for pair in ("B-H", "H-M"):
            self.assertEqual(detail(pairwise[pair])["status"], "STOP")
            self.assertIn(self.dates[-1], detail(pairwise[pair])["reason"])
        self.assertIsNone(audit_chain(pairwise))

    def test_no_intermediate_logarithm_is_needed(self):
        books = self.books((100, 0, 100), (100, 99, 101), (200, 220, 240))
        pairwise = effects(self.period, books)
        self.assertEqual(audit_chain(pairwise), 2)
        self.assertEqual(detail(pairwise["B-M"])["status"], "OK")

    def test_duplicate_close_is_stop_and_empty_value_is_unknown(self):
        rows = [
            {"year": "2019", "model": model, "date": day, "nav_usd": "100"}
            for model in MODELS for day in self.dates
        ]
        other_periods = [
            Period(year, 1, year + "-01-02", year + "-01-04", 2) for year in ("2020", "2021")
        ]
        rows[-1]["nav_usd"] = ""
        source = read_nav([*rows, rows[1]], [self.period, *other_periods])
        self.assertIsInstance(source["2019", "B"][self.dates[1]], Issue)
        pairwise = effects(self.period, source)
        self.assertEqual(detail(pairwise["B-H"])["status"], "STOP")
        self.assertEqual(detail(pairwise["H-M"])["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
