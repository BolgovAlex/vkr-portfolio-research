"""Проверки ориентиров, границ и строгих сравнений R50"""

from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r50.results.sol_1.inputs import HANDOFF, MODELS, InputError, load
from research.hq_reviews.r50.results.sol_1.run import calculate, write_outputs
from research.hq_reviews.r50.results.sol_1.scale import (
    PERIODS, combined, drawdown, drawdown_cap, normalize, strict_interval,
    turnover_cap, variance, volatility_pct,
)


class RiskTests(unittest.TestCase):
    def test_entire_pair_set_and_its_witness(self):
        path = (Fraction(1), Fraction(7, 10), Fraction(2), Fraction(29, 20))
        self.assertEqual(drawdown(path).trough, 1)
        ceiling = Fraction(1, 10)
        cap, pair = drawdown_cap(path, ceiling)
        self.assertEqual((cap, pair), (Fraction(2, 9), (2, 3)))
        reached = combined(path, cap)
        self.assertEqual(1 - reached[3] / reached[2], ceiling)
        self.assertTrue(all(1 - reached[j] / reached[i] <= ceiling for i, j in combinations(range(4), 2)))
        self.assertGreater(drawdown(combined(path, cap + Fraction(1, 1000))).size, ceiling)

    def test_zero_ceilings_and_first_extreme(self):
        x = tuple(map(Fraction, (1, 2, 2, 3)))
        self.assertEqual(drawdown_cap(x, 0), (1, None))
        self.assertEqual(drawdown_cap((Fraction(1), Fraction(9, 10)), 0), (0, (0, 1)))
        self.assertEqual(turnover_cap(Fraction(0), Fraction(0)), 1)
        self.assertEqual(turnover_cap(Fraction(2), Fraction(0)), 0)
        levels = (Fraction(1), Fraction(1), Fraction(9, 10), Fraction(1), Fraction(9, 10))
        self.assertEqual((drawdown(levels).peak, drawdown(levels).trough, drawdown(levels).recovery), (0, 2, 3))
        self.assertIsNone(drawdown(levels[:3]).recovery)

    def test_variance_uses_simple_daily_returns_and_n_minus_1(self):
        values = normalize((100, 110, 99))
        self.assertEqual(variance(values), Fraction(1, 50))
        self.assertEqual(str(volatility_pct(variance(values))), "14.142136")
        self.assertEqual(variance(normalize((1, 1, 1))), 0)

    def test_only_strictly_winning_intervals(self):
        for slope, target, cap, expected in (
            (2, 1, 1, "(1/2,1]"), (1, 1, 1, "EMPTY"),
            (-2, -1, 1, "[0,1/2)"), (-1, 0, 1, "EMPTY"),
            (0, -1, 0, "[0,0]"), (0, 0, 1, "EMPTY"),
            (1, 0, Fraction(1, 2), "(0,1/2]"),
        ):
            with self.subTest(slope=slope, target=target, cap=cap):
                self.assertEqual(strict_interval(Fraction(slope), Fraction(target), Fraction(cap)), expected)


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dates, cls.levels, cls.trades, cls.market = load(ROOT)
        cls.tables = calculate(ROOT)

    def test_january_index_start_exclusion_and_accruals(self):
        path = {row["date"]: row for row in self.tables["index_path.csv"]}
        first = path["2020-01-02"]
        self.assertEqual(len(path), 21)
        self.assertEqual(first["price_level"], Fraction(4, 5))
        self.assertEqual(first["cumulative_rights"], 0)
        self.assertEqual(first["index_cash_level"], Fraction(1, 5))
        self.assertEqual(first["index_level"], 1)
        self.assertEqual(path["2020-01-06"]["cumulative_rights"], Fraction(32, 15_654 * 20))
        for day1, day2 in (("2020-01-23", "2020-01-24"), ("2020-01-17", "2020-01-21")):
            self.assertEqual(path[day1]["cumulative_rights"], path[day2]["cumulative_rights"])
        for row in path.values():
            self.assertEqual(row["cash_benchmark_level"], 1)
            self.assertEqual(row["index_level"], row["price_level"] + row["cumulative_rights"] + row["index_cash_level"])

    def test_first_fills_weights_and_daily_decomposition(self):
        summary = {row["series"]: row for row in self.tables["benchmarks.csv"]}
        self.assertEqual(set(summary), {*MODELS, "EQUAL", "CASH"})
        for model in MODELS:
            start = self.levels[model][1]
            row = summary[model]
            self.assertEqual(row["initial_cash_share"], Fraction(start.cash, start.nav))
            self.assertEqual(row["initial_equity_share"], Fraction(start.equity, start.nav))
            path = [v for v in self.tables["date_contributions.csv"] if v["model"] == model]
            self.assertEqual(len(path), 21)
            total = Fraction()
            for step, point in enumerate(path, 1):
                self.assertEqual(point["level"], Fraction(self.levels[model][step].nav, start.nav))
                total += point["price_daily"] + point["rights_daily"]
                self.assertEqual(total, point["level"] - point["index_level"])
            issues = [v for v in self.tables["issue_contributions.csv"] if v["model"] == model]
            self.assertEqual(len(issues), 16)
            self.assertEqual(sum(v["start_weight"] for v in issues), row["initial_equity_share"])
            self.assertEqual(sum(v["quantity"] for v in issues),
                             sum(deal.qty for deal in self.trades[model] if deal.execution == "2020-01-02"))
            self.assertEqual(sum(v["total_contribution"] for v in issues), total)

    def test_scale_against_all_pairs_and_actual_turnover(self):
        rows = self.tables["scale.csv"]
        self.assertEqual(len(rows), 6)
        h_jan = next(row for row in rows if (row["period"], row["model"]) == ("JAN", "H"))
        self.assertEqual(h_jan["joint_cap"], 1)
        for row in rows:
            model = row["model"]
            a, b = PERIODS[row["period"]]
            values = normalize(tuple(v.nav for v in self.levels[model][a:b + 1]))
            actual = sum(abs(deal.qty) * deal.cents * 10_000 for deal in self.trades[model]
                         if self.dates[a] < deal.execution <= self.dates[b])
            self.assertEqual(row["raw_turnover"], Fraction(actual, self.levels[model][a].nav))
            cap = row["joint_cap"]
            path = combined(values, cap)
            results = [1 - path[j] / path[i] for i, j in combinations(range(len(values)), 2)]
            self.assertEqual(max(results), row["drawdown_at_joint"])
            self.assertLessEqual(max(results), row["m_drawdown"])
            self.assertLessEqual(row["raw_turnover"] * cap, row["m_turnover"])
            if cap < 1:
                up = (cap + 1) / 2
                worse = combined(values, up)
                self.assertTrue(row["raw_turnover"] * up > row["m_turnover"]
                                or any(1 - worse[j] / worse[i] > row["m_drawdown"]
                                       for i, j in combinations(range(len(values)), 2)))

    def test_strict_results_and_components(self):
        nonempty = [row for row in self.tables["strict_intervals.csv"] if row["strictly_above_both"] != "EMPTY"]
        self.assertEqual(len(nonempty), 1)
        h_jan = nonempty[0]
        self.assertEqual((h_jan["period"], h_jan["model"]), ("JAN", "H"))
        self.assertEqual(h_jan["strictly_above_both"], "(2678760785/2699267696,1]")
        for row in self.tables["strict_intervals.csv"]:
            self.assertEqual(row["cash_component_at_joint"] + row["book_component_at_joint"],
                             row["excess_vs_m_at_joint"])
            self.assertEqual(row["cash_excess_vs_m"] + row["book_growth_at_joint"], row["excess_vs_m_at_joint"])

    def test_missing_and_changed_input_fail_closed(self):
        with TemporaryDirectory() as work:
            root = Path(work).resolve()
            with self.assertRaises(InputError) as missing:
                load(root)
            self.assertEqual(missing.exception.status, "UNKNOWN")
            handoff = root / HANDOFF
            handoff.parent.mkdir(parents=True)
            handoff.write_bytes(b"changed")
            with self.assertRaises(InputError) as changed:
                load(root)
            self.assertEqual(changed.exception.status, "STOP")

    def test_output_bytes_and_retained_statuses(self):
        output = HERE / "output"
        receipt = json.loads((output / "receipt.json").read_bytes())
        self.assertEqual(receipt["real_transition_2020_03_02"], "STOP")
        self.assertEqual(receipt["real_next_execution"], "UNKNOWN")
        self.assertEqual(receipt["annual_risk"], "UNKNOWN")
        self.assertEqual(receipt["output_rows"], {name: len(rows) for name, rows in self.tables.items()})
        with TemporaryDirectory() as tmp:
            result = Path(tmp) / "out"
            write_outputs(result, self.tables, receipt)
            self.assertEqual({p.name for p in result.iterdir()}, {p.name for p in output.iterdir()})
            for path in result.iterdir():
                self.assertEqual(path.read_bytes(), (output / path.name).read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
