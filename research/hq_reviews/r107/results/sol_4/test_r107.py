import csv
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from breadth_analysis import (
    aligned_months, annual_statistics, duration, history_cost, horizon_outputs, match_bounds, period_statistics,
)
from run import R107, read_rows, run

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / R107).is_dir())
WHOLE = "WHOLE_WINDOW"
FULL = "FULL_CALENDAR_MASK"


class BoundsTests(unittest.TestCase):
    def test_importlib_public_math_is_self_contained(self):
        spec = importlib.util.spec_from_file_location("r107_public_breadth", Path(__file__).with_name("breadth_analysis.py"))
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.match_bounds(4, 3, 2), {
            "outside_lower": 1, "outside_upper": 4, "price_deficit_lower": 2, "price_deficit_upper": 4,
        })

    def test_conditional_lower_is_clipped_and_unknown_is_not_zero(self):
        self.assertEqual(match_bounds(1, 3, 2), {
            "outside_lower": 0, "outside_upper": 1, "price_deficit_lower": 0, "price_deficit_upper": 1,
        })
        self.assertEqual(match_bounds(4, None, 2), {
            "outside_lower": None, "outside_upper": 4, "price_deficit_lower": 2, "price_deficit_upper": 4,
        })
        self.assertIsNone(match_bounds(None, 3, 2)["outside_upper"])
        self.assertEqual(match_bounds(0, 3, 2)["price_deficit_lower"], 0)

    def test_counts_are_integral_and_resource_nested(self):
        for inputs in ((True, 3, 2), (4.0, 3, 2), (-1, 3, 2), (4, 1, 2)):
            with self.subTest(inputs=inputs), self.assertRaisesRegex(ValueError, "^STOP"):
                match_bounds(*inputs)

    def test_monthly_bounds_are_summed_after_clipping(self):
        rows = aligned_months([
            {"ym": "197112", "n1": 1, "members": 3, "x60": 2, "mask": 0},
            {"ym": "197201", "n1": 4, "members": 2, "x60": 1, "mask": 1},
        ])
        result = period_statistics(rows[:2], 1, WHOLE)
        self.assertEqual(result["pairs"], 5)
        self.assertEqual(result["outside_lower"], 2)
        self.assertEqual(result["price_deficit_lower"], 3)
        self.assertEqual(result["max_compatible_price_matches"], 2)
        self.assertEqual(result["outside_upper"], 5)


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.raw = list(read_rows(ROOT))
        self.rows = aligned_months(self.raw)

    def test_full_month_grid_and_exact_window_edges(self):
        self.assertEqual(len(self.rows), 600)
        self.assertEqual((self.rows[0]["ym"], self.rows[0]["return_month"]), ("197112", "1972-01"))
        self.assertEqual((self.rows[-1]["ym"], self.rows[-1]["return_month"]), ("202111", "2021-12"))
        self.assertEqual(self.rows[-300]["signal"], "1996-12-31")
        self.assertEqual(self.rows[0]["outside_lower_62"], 1747 - 500)
        self.assertEqual(self.rows[0]["price_deficit_lower_62"], 1747)

    def test_missing_month_is_unknown_and_stops_verified_suffix(self):
        gap = aligned_months([*self.raw[:-2], self.raw[-1]])
        self.assertEqual(gap[-2]["return_month"], "2021-11")
        self.assertIsNone(gap[-2]["n62"])
        self.assertIsNone(gap[-2]["price_deficit_lower_62"])
        self.assertEqual(gap[-2]["status"], "UNKNOWN")
        self.assertIsNone(period_statistics(gap[-300:], 62, WHOLE)["pairs"])
        self.assertIsNone(period_statistics(gap[-300:], 62, FULL)["months"])
        tail = duration(gap, 62, 5000, WHOLE)
        self.assertEqual((tail["qualifying_months_to_end"], tail["full_calendar_years_to_end"]), (1, 0))
        self.assertEqual(tail["duration_status"], "UNKNOWN")
        self.assertEqual(tail["first_break_return_month"], "2021-11")

    def test_later_counts_do_not_change_any_earlier_month(self):
        changed = aligned_months([*self.raw[:-1], dict(self.raw[-1], n62=self.raw[-1]["n62"] + 1)])
        shortened = aligned_months(self.raw[:300])
        self.assertEqual(changed[:-1], self.rows[:-1])
        self.assertEqual(shortened[:300], self.rows[:300])
        self.assertEqual(shortened[300]["status"], "UNKNOWN")
        self.assertNotEqual(changed[-1]["outside_lower_62"], self.rows[-1]["outside_lower_62"])

    def test_duplicate_order_mask_nesting_and_dates_stop(self):
        bad_inputs = (
            [self.raw[0], *self.raw],
            [self.raw[1], self.raw[0], *self.raw[2:]],
            [dict(self.raw[0], n61=1000), *self.raw[1:]],
            [dict(self.raw[0], return_month="1972-02"), *self.raw[1:]],
            [dict(self.raw[0], signal="1972-01-31"), *self.raw[1:]],
            [dict(self.raw[0], mask=2), *self.raw[1:]],
        )
        for rows in bad_inputs:
            with self.subTest(first=rows[0]["ym"]), self.assertRaisesRegex(ValueError, "^STOP"):
                aligned_months(rows)
        with self.assertRaisesRegex(ValueError, "^STOP сигнал вне согласованного периода$"):
            aligned_months([*self.raw, dict(self.raw[-1], ym="202112")])

    def test_annual_sum_and_four_window_findings(self):
        annual = annual_statistics(self.rows)
        self.assertEqual(len(annual), 200)
        self.assertEqual({row["months"] for row in annual}, {12})
        whole = [
            row for row in horizon_outputs(self.rows)[0]
            if row["scope"] == WHOLE and row["depth"] == 62
        ]
        self.assertEqual([row["pairs"] for row in whole], [1586827, 2124022, 2357850, 2709070])
        self.assertEqual([row["minimum"] for row in whole], [4839, 3784, 3737, 1747])
        self.assertEqual([row["outside_lower"] for row in whole], [1436426, 1913621, 2117449, 2408669])
        self.assertEqual([row["price_deficit_lower"] for row in whole], [1448519, 1929572, 2138336, 2449779])
        self.assertEqual(whole[0]["pairs"], sum(row["pairs"] for row in annual if row["year"] >= 1997 and row["depth"] == 62))

    def test_history_loss_and_mask_resource(self):
        short = self.rows[-300:]
        extensive = history_cost(short, 12, 61, WHOLE)
        additional = history_cost(short, 61, 62, WHOLE)
        self.assertEqual((extensive["pairs_before"], extensive["lost_pairs"]), (2205301, 607913))
        self.assertEqual((additional["pairs_before"], additional["lost_pairs"]), (1597388, 10561))
        masked = period_statistics(self.rows, 62, FULL)
        self.assertEqual((masked["months"], masked["pairs"], masked["x60_resource_pairs"]), (311, 1640660, 143441))
        self.assertEqual(masked["price_deficit_lower"], 1497219)

    def test_exact_limit_inclusive_and_calendar_years_not_month_count(self):
        sample = [
            {"n62": 1999, "return_month": "2021-10", "signal": "2021-09-30", "mask": 1},
            {"n62": 2000, "return_month": "2021-11", "signal": "2021-10-29", "mask": 1},
            {"n62": 2100, "return_month": "2021-12", "signal": "2021-11-30", "mask": 1},
        ]
        run_result = duration(sample, 62, 2000, WHOLE)
        self.assertEqual(run_result["qualifying_months_to_end"], 2)
        self.assertEqual(run_result["full_calendar_years_to_end"], 0)
        self.assertEqual(run_result["first_break_return_month"], "2021-10")
        self.assertEqual(run_result["first_break_count"], 1999)

    def test_first_break_by_depth_and_full_mask(self):
        n61 = duration(self.rows, 61, 3000, WHOLE)
        n62 = duration(self.rows, 62, 3000, WHOLE)
        self.assertEqual((n61["qualifying_months_to_end"], n61["full_calendar_years_to_end"],
                          n61["first_break_return_month"]), (528, 44, "1977-12"))
        self.assertEqual((n62["qualifying_months_to_end"], n62["full_calendar_years_to_end"],
                          n62["first_break_return_month"]), (527, 43, "1978-01"))
        last = duration(self.rows, 62, 5000, WHOLE)
        self.assertEqual((last["full_calendar_years_to_end"], last["first_full_year"], last["first_break_return_month"]),
                         (10, 2012, "2011-11"))
        full = duration(self.rows, 62, 3000, FULL)
        self.assertEqual((full["qualifying_months_to_end"], full["full_calendar_years_to_end"],
                          full["first_break_reason"], full["first_break_return_month"]),
                         (311, 25, "OUTSIDE_FULL_MASK", "1996-01"))
        all_months = duration(self.rows, 1, 500, WHOLE)
        self.assertEqual(all_months["first_break_reason"], "WINDOW_BOUNDARY")
        self.assertIsNone(all_months["first_break_signal"])


class PublishedOutputTests(unittest.TestCase):
    def test_public_repeat_contains_exact_breadth_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "result"
            run(ROOT, out)
            with (out / "breadth.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames, ["years", "depth", "months", "pairs", "minimum", "outside_lower"])
                rows = list(reader)
            self.assertEqual(len(rows), 16)
            self.assertEqual(rows[3], {"years": "25", "depth": "62", "months": "300", "pairs": "1586827",
                                       "minimum": "4839", "outside_lower": "1436426"})
            with (out / "duration.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 160)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["source_physical_end_claim"], "STOP")
            self.assertEqual(summary["actual_panel_index_intersection"], "UNKNOWN")
            self.assertEqual(summary["wide_market_run"], "STOP")
            self.assertEqual(summary["wide_market_account_years"], 0)


if __name__ == "__main__":
    unittest.main()
