from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import inspect_valuation, valuation
from run import load_tables, write_result
from study import analyze, rank


ROOT = Path(__file__).resolve().parents[5]


def mark(**overrides):
    return dict({"date": "2020-06-02", "paths": "1", "reason": "PATH", "main": "10.03", "cta_first": "10.05",
                 "segment_start": "2020-06-01", "first_unknown": "", "split": "1", "after": "1"}, **overrides)


class ValuationTests(unittest.TestCase):
    def test_exit_is_zero_without_a_quote(self):
        self.assertEqual(valuation(17, 0, {}), dict(main_usd=0, cta_usd=0, status="OK"))
        self.assertIsNone(valuation(17, None, {})["main_usd"])

    def test_each_price_is_optional_and_exact(self):
        result = valuation(3, 5, mark(main=""))
        self.assertEqual(result, dict(main_usd=None, cta_usd=Fraction(5025, 100), status="UNKNOWN"))

    def test_missing_row_is_distinct_from_outside_and_unknown_unit(self):
        outside = mark(paths="0", reason="OUTSIDE", main="", cta_first="")
        for row, reason in (({}, "NO_MARK_ROW"), (outside, "OUTSIDE"),
                            (mark(first_unknown="2020-06-01"), "UNIT_UNKNOWN"), (mark(after="UNKNOWN"), "UNIT_UNKNOWN")):
            with self.subTest(reason=reason):
                result, observed = inspect_valuation(4, 5, row)
                self.assertEqual((result["status"], observed), ("UNKNOWN", reason))
                self.assertIsNone(result["main_usd"])
                self.assertIsNone(result["cta_usd"])

    def test_first_day_with_fresh_entry_is_distinct_from_transferred_stock(self):
        first = mark(segment_start="2020-06-02")
        held, reason = inspect_valuation(2, 5, first)
        self.assertEqual((held["status"], reason), ("UNKNOWN", "CARRY_AT_SEGMENT_START"))
        fresh, reason = inspect_valuation(0, 5, first)
        self.assertEqual((fresh["main_usd"], reason), (Fraction(5015, 100), "FRESH_SEGMENT"))

    def test_book_quantity_is_already_in_current_units(self):
        plain = valuation(3, 5, mark())
        self.assertEqual(valuation(3, 5, mark(split="2", after="4")), plain)
        self.assertEqual(valuation(3, 5, mark(first_unknown="2020-06-03")), plain)

    def test_bad_structure_raises(self):
        for before, after, row in ((-1, 0, mark()), (0, True, mark()), (1, 2, mark(main="0")),
                                   (1, 2, mark(paths="0")), (0, 4, mark(cta_first=10.05))):
            with self.subTest(before=before, after=after, row=row), self.assertRaises(ValueError):
                valuation(before, after, row)


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = load_tables(ROOT)
        cls.result = analyze(cls.tables)

    def mutate(self, table, at, **updates):
        rows = list(self.tables[table])
        indexes = [i for i, row in enumerate(rows) if all(row[k] == v for k, v in at.items())]
        self.assertEqual(len(indexes), 1)
        if updates:
            rows[indexes[0]] = dict(rows[indexes[0]], **updates)
        else:
            del rows[indexes[0]]
        return dict(self.tables, **{table: rows})

    def test_full_totals_and_nine_independent_prefixes(self):
        self.assertEqual(len(self.result["book_days"]), 2280)
        self.assertEqual(sum(row["signal"] == "1" for row in self.result["book_days"]), 108)
        self.assertTrue(all(row["main_usd"] == row["cta_usd"] == row["saved_usd"]
                            and row["composition_status"] == "OK" for row in self.result["book_days"]))
        self.assertEqual(len(self.result["coverage"]), 18)
        for row in self.result["coverage"]:
            with self.subTest(row=row):
                length = 254 if row["year"] == "2020" else 253
                self.assertEqual((row["dates"], row["compared_dates"], row["exact_prefix"]), (length, length, length))
                self.assertEqual((row["signals"], row["max_abs_gap_usd"], row["first_limit"]), (12, 0, ""))

    def test_proven_conditional_zero_never_changes_original_unknown(self):
        cases = self.result["r70_cases"]
        self.assertEqual(len(cases), 819)
        self.assertEqual(len({(row["issue"], row["date"]) for row in cases}), 273)
        self.assertEqual(Counter(row["year"] for row in cases), {"2019": 183, "2020": 129, "2021": 507})
        self.assertTrue(all((row["r70_status"], row["r79_status"], row["pre"], row["post"]) ==
                            ("UNKNOWN", "ZERO_EXPOSURE", 0, 0) for row in cases))

    def test_fresh_entry_and_full_exit_counts(self):
        counts = Counter(row["reason"] for row in self.result["boundaries"])
        self.assertEqual(counts, {"NO_POSITION": 419, "FRESH_SEGMENT": 12})
        self.assertEqual(len(self.result["start_keys"]), 6)
        fresh = next(row for row in self.result["boundaries"] if
                     (row["year"], row["date"], row["model"], row["issue"]) == ("2019", "2019-11-01", "B", "22"))
        self.assertEqual((fresh["pre"], fresh["post"], fresh["main_usd"]), (0, 73, Fraction(564728, 100)))

    def test_all_three_totals_have_a_common_cent_grid_witness(self):
        rows = self.result["price_witness"]
        self.assertEqual({row["model"] for row in rows}, {"H", "B", "M"})
        for row in rows:
            da = row["alt_a_usd"] - row["price_a_usd"]
            db = row["alt_b_usd"] - row["price_b_usd"]
            self.assertEqual((da, db), (Fraction(7, 100), Fraction(-1, 100)))
            self.assertEqual(row["qty_a"] * da + row["qty_b"] * db, 0)
        active = [row for row in self.result["price_rank"] if row["issue_count"]]
        self.assertEqual(len(active), 757)
        self.assertTrue(all(row["rank"] == 3 and row["identified"] == 0 for row in active))
        self.assertEqual((min(row["free_prices"] for row in active), max(row["free_prices"] for row in active)), (6, 13))
        self.assertEqual(rank([(0, 4, 1), (0, 8, 2), (2, 0, 0)]), 2)

    def test_incomplete_composition_cannot_make_case_zero(self):
        issue = next(row["issue"] for row in self.tables["positions"]
                     if (row["year"], row["date"]) == ("2019", "2019-02-07") and int(row["post_H"]) > 0)
        results = analyze(self.mutate("positions", dict(year="2019", date="2019-02-07", issue=issue)))
        row = next(row for row in results["r70_cases"] if
                   (row["year"], row["date"], row["model"], row["issue"]) == ("2019", "2019-02-07", "H", "80"))
        self.assertEqual((row["r79_status"], row["r70_status"], row["pre"], row["post"]),
                         ("UNKNOWN", "UNKNOWN", None, None))
        self.assertEqual(row["r79_reason"], "POSITION_COUNT_MISMATCH")
        later = next(row for row in results["book_days"] if
                     (row["year"], row["date"], row["model"]) == ("2019", "2019-02-08", "H"))
        self.assertEqual(later["composition_reason"], "UPSTREAM_COMPOSITION")

    def test_exact_count_does_not_hide_impossible_phase_change(self):
        locator = dict(year="2019", date="2019-03-01", issue="81")
        before = int(next(row["pre_H"] for row in self.tables["positions"] if all(row[k] == v for k, v in locator.items())))
        result = analyze(self.mutate("positions", locator, pre_H=str(before + 1)))
        row = next(row for row in result["book_days"] if
                   (row["year"], row["date"], row["model"]) == ("2019", "2019-03-01", "H"))
        self.assertEqual(row["post_count"], row["position_count"])
        self.assertEqual((row["composition_status"], row["composition_reason"]), ("STOP", "CARRY_MISMATCH"))

    def test_unit_break_does_not_vanish_when_next_quote_is_known(self):
        result = analyze(self.mutate("marks", dict(issue="81", date="2019-01-03"), segment_start="2019-01-03"))
        affected = {row["date"]: row["reason"] for row in result["valuation_limits"]
                    if (row["model"], row["issue"], row["scenario"]) == ("H", "81", "main_usd")}
        self.assertEqual(affected["2019-01-03"], "CARRY_AT_SEGMENT_START")
        self.assertEqual(affected["2019-01-04"], "UNIT_CARRY_UNKNOWN")

    def test_first_gap_and_first_unresolved_are_different(self):
        case = dict(year="2019", date="2019-01-03", model="H")
        base = next(Fraction(row["marked_positions_usd"]) for row in self.tables["books"]
                    if all(row[k] == v for k, v in case.items()))
        result = analyze(self.mutate("books", case, marked_positions_usd=str(base + 2)))
        def coverage(data, scenario):
            return next(row for row in data["coverage"]
                        if (row["year"], row["model"], row["scenario"]) == ("2019", "H", scenario))
        row = coverage(result, "main")
        self.assertEqual((row["first_gap"], row["first_gap_usd"], row["max_abs_gap_usd"]), ("2019-01-03", -2, 2))
        self.assertEqual((row["first_limit"], row["comparable_prefix"], row["exact_prefix"]), ("", 253, 2))

        missing = analyze(self.mutate("marks", dict(issue="81", date="2019-01-03"), main=""))
        main, cta = coverage(missing, "main"), coverage(missing, "cta")
        self.assertEqual((main["first_limit"], main["first_limit_reason"], main["first_gap"]),
                         ("2019-01-03", "PRICE_UNKNOWN", ""))
        self.assertEqual((cta["exact_dates"], cta["unresolved_price_unit_rows"]), (253, 0))

    def test_duplicate_or_out_of_scope_observation_is_structural(self):
        tables = dict(self.tables, books=[*self.tables["books"], self.tables["books"][0]])
        with self.assertRaisesRegex(ValueError, "Дубликат"):
            analyze(tables)
        tables = dict(self.tables, marks=[*self.tables["marks"], dict(mark(date="2022-01-01"), issue="1")])
        with self.assertRaisesRegex(ValueError, "границей"):
            analyze(tables)

    def test_writes_stop_and_unknown_in_normal_output(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            write_result(ROOT, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["strict_r70"]["status"], "UNKNOWN")
            self.assertEqual(summary["restrictions"]["strict_FE_calendar"], "STOP")
            self.assertEqual(summary["price_identification"]["individually_identified_prices"], 0)
            self.assertEqual(summary["valuation"]["main"]["exact_dates"], 2280)
