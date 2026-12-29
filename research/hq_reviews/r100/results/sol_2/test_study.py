"""Авторские проверки глубины, строгих границ и пустых полей"""

import csv
from fractions import Fraction as F
import json
from pathlib import Path
from shutil import copyfile
import tempfile
import unittest

import run
from study import BPS, FEES, PAIRS, Close, OnceCurve, Point, comparison, drawdown, exit_value, limit_test, once_curve, pair_range, threshold


ROOT = Path(__file__).resolve().parents[5]
SHARED = ROOT / "research/hq_reviews/r100/shared"


def reference(close, b, f):
    result = exit_value(close, b, f)
    amounts = dict(nav=close.nav, cash=close.cash, sales=close.sales, rights=close.rights, stocks=close.stocks,
                   gross=result.gross, fee=result.fee, net=result.net, value=result.value)
    return dict(year="2021", model="H", date=close.date,
                **{f"{name}_micro": str(value) if value is not None else "" for name, value in amounts.items()})


class FormulaTest(unittest.TestCase):
    def setUp(self):
        self.history = [
            Close("2020-12-31", F(100_000), F(100_000), F(0), F(0), F(0)),
            Close("2021-01-04", F(99_000), F(99_000), F(0), F(0), F(0)),
            Close("2021-12-31", F(120_000), F(0), F(0), F(0), F(120_000)),
        ]
        self.points = [Point(row.date, row.nav, "MARK") for row in self.history]

    def test_fee_uses_reduced_price_and_cash_excludes_unsettled_amounts(self):
        close = Close("2021-12-31", F(10_600_000_000), F(300_000_000), F(200_000_000),
                      F(100_000_000), F(10_000_000_000))
        result = exit_value(close, 10, 3)
        self.assertEqual(result.gross, 9_990_000_000)
        self.assertEqual(result.fee, 2_997_000)
        self.assertEqual(result.net, 9_987_003_000)
        self.assertEqual(result.sales_settled, 10_487_003_000)
        self.assertEqual(result.value, 10_587_003_000)
        self.assertEqual(exit_value(close, 0, 0).value, close.nav)

    def test_strict_equality_retains_earliest_trough_and_last_mark_peak_is_allowed(self):
        curve = once_curve(self.points, self.history[-1], 0)
        edge = threshold(curve)
        self.assertEqual(edge["equality_b"], 100)
        self.assertEqual(edge["infimum_b"], 100)
        self.assertEqual(edge["first_integer_b"], 101)
        self.assertFalse(edge["attained"])
        for b in (F(99), F(100), F(10001, 100)):
            with self.subTest(b=b):
                original, once, _, final_only, _, _ = comparison(
                    self.points, self.history, b, 0, reference(self.history[-1], b, 0)
                )
                self.assertEqual(once.depth, curve.depth(b))
                if b <= 100:
                    self.assertEqual(once, original)
                    self.assertEqual(once.trough.date, "2021-01-04")
                    self.assertLessEqual(final_only, original.depth)
                else:
                    self.assertEqual(once.peak.date, once.trough.date)
                    self.assertEqual(once.peak.phase, "MARK")
                    self.assertEqual(once.trough.phase, "EXIT")
                    self.assertGreater(final_only, original.depth)

    def test_zero_endpoint_closed_open_and_upper_equality(self):
        closed = threshold(OnceCurve(F(0), F(1, 100), F(1, 10_000)))
        self.assertEqual((closed["infimum_b"], closed["attained"], closed["first_integer_b"]), (0, True, 0))
        opened = threshold(OnceCurve(F(0), F(0), F(1, 10_000)))
        self.assertEqual((opened["infimum_b"], opened["attained"], opened["first_integer_b"]), (0, False, 1))
        empty = threshold(OnceCurve(F(1, 20), F(0), F(1, 10_000)))
        self.assertEqual((empty["state"], empty["equality_b"], empty["infimum_b"]), ("EMPTY", 500, None))

    def test_no_terminal_stocks_has_no_slope_or_threshold(self):
        old = self.history[-1]
        sold = Close(old.date, old.nav, old.nav, F(0), F(0), F(0))
        curve = once_curve(self.points, sold, 50)
        self.assertEqual(curve.slope, 0)
        self.assertEqual(threshold(curve)["state"], "EMPTY")
        self.assertIsNone(threshold(curve)["equality_b"])

    def test_earliest_trough_then_earliest_tied_peak(self):
        values = (100, 100, 75, 120, 90)
        points = [Point(f"2021-01-0{i}", F(val), "MARK") for i, val in enumerate(values, 1)]
        result = drawdown(points)
        self.assertEqual(result.depth, F(1, 4))
        self.assertEqual(result.peak.date, "2021-01-01")
        self.assertEqual(result.trough.date, "2021-01-03")

    def test_directional_tolerance_includes_equality(self):
        self.assertEqual(limit_test(F(1, 20)), "PASS")
        self.assertEqual(limit_test(F(-1, 10)), "PASS")
        self.assertEqual(limit_test(F(1, 20) + F(1, 10**9)), "FAIL")
        self.assertEqual(limit_test(None), "UNKNOWN")

    def test_continuous_pair_max_can_be_interior(self):
        left = OnceCurve(F(1, 10), F(8, 100), F(4, 10_000))
        right = OnceCurve(F(95, 1000), F(2, 100), F(8, 10_000))
        result = pair_range(left, right)
        self.assertEqual(result["max_b"], F(375, 4))
        self.assertEqual(result["max_gap"], F(9, 400))
        self.assertEqual(result["continuous_test"], "PASS")
        self.assertEqual(pair_range(None, right)["continuous_test"], "UNKNOWN")


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class OutputTest(unittest.TestCase):
    def test_complete_grid_thresholds_and_values_against_published_checks(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "output"
            run.run(ROOT, output)
            detail, pairs, horizons, limits = (read_rows(output / (name+".csv"))
                                               for name in ("drawdown", "pairs", "thresholds", "pair_limits"))
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual([len(detail), len(pairs), len(horizons), len(limits)], [270, 270, 54, 54])
        self.assertEqual(summary["source_end_checks"], {"OK": 270, "UNKNOWN": 0})
        self.assertEqual(summary["counts"]["deepened"], 30)
        self.assertEqual(summary["counts"]["continuous_pass"], len(limits))
        for row in detail:
            if row["b"] == row["f"] == "0":
                self.assertEqual(row["original"], row["once"])
                self.assertEqual(row["once"], row["series"])
            self.assertEqual(row["status"], "OK")
        for r in pairs:
            self.assertEqual(r["original_test"], "PASS")
            self.assertEqual(r["once_test"], "PASS")
        for limit in limits:
            relevant = [row for row in pairs if (row["year"], row["pair"], row["f"]) ==
                        (limit["year"], limit["pair"], limit["f"])]
            self.assertEqual(len(relevant), len(BPS))
            self.assertTrue(all(F(limit["min_gap"]) <= F(row["once_gap"]) <= F(limit["max_gap"]) for row in relevant))
        self.assertEqual({row["pair"] for row in limits}, {f"{l}-{r}" for l, r in PAIRS})
        self.assertEqual({int(row["f"]) for row in limits}, set(FEES))
        error = summary["errors"]["series_vs_once"]
        self.assertEqual((error["year"], error["model"], error["b"], error["f"]), ("2021", "B", 500, 50))
        self.assertEqual((error["once_peak"], error["once_trough"], error["series_peak"], error["series_trough"]),
                         ("2021-07-27", "2021-10-12", "2020-12-31", "2021-03-04"))

    def modified_run(self, when, column):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            shared = root / "research/hq_reviews/r100/shared"
            shared.mkdir(parents=True)
            copyfile(SHARED / "end.csv", shared / "end.csv")
            days = read_rows(SHARED / "days.csv")
            for row in days:
                if (row["year"], row["model"], row["date"]) == ("2021", "H", when):
                    row[column] = ""
            run.write_csv(shared / "days.csv", days)
            output = root / "output"
            run.run(root, output)
            details = read_rows(output / "drawdown.csv")
            pairs = read_rows(output / "pairs.csv")
            limits = read_rows(output / "thresholds.csv")
        filtered = [r for r in details if (r["year"], r["model"]) == ("2021", "H")]
        return filtered, pairs, limits

    def test_missing_interior_stocks_affect_only_alternative_series(self):
        rows, pairs, _ = self.modified_run("2021-03-04", "stocks_micro")
        self.assertEqual(len(rows), 30)
        for row in rows:
            self.assertEqual([row["status"],row["original_status"],row["once_status"],row["series_status"]],
                             ["UNKNOWN","OK","OK","UNKNOWN"])
            self.assertEqual(row["series"], "")
            self.assertEqual(row["end_check"], "OK")
        self.assertTrue(all(r["once_test"] == "PASS" for r in pairs))

    def test_missing_terminal_right_only_blocks_dependent_values(self):
        rows, pairs, bounds = self.modified_run("2021-12-31", "rights_micro")
        for r in rows:
            self.assertEqual((r["original_status"], r["once_status"], r["series_status"]), ("OK", "UNKNOWN", "UNKNOWN"))
            self.assertEqual((r["exit_value_micro"], r["once_trough_is_exit"]), ("", ""))
            self.assertNotEqual(r["cash_if_sales_settled_micro"], "")
            self.assertEqual(r["end_check"], "UNKNOWN")
        for p in pairs:
            unknown = p["year"] == "2021" and "H" in p["pair"]
            self.assertEqual(p["original_test"], "PASS")
            self.assertEqual(p["once_test"], "UNKNOWN" if unknown else "PASS")
        affected = [r for r in bounds if (r["year"], r["model"]) == ("2021", "H")]
        self.assertEqual(len(affected), len(FEES))
        self.assertTrue(all(r["status"] == "UNKNOWN" and not r["infimum_b"] for r in affected))


if __name__ == "__main__":
    unittest.main()
