"""Проверки нормирования, состава полного цикла и оценки выхода R56"""

from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r56.results.sol_1.chart import build_chart
from research.hq_reviews.r56.results.sol_1.cycle import Cycle, decompose
from research.hq_reviews.r56.results.sol_1.inputs import EXECUTIONS, FEES, LAST, MODELS, Trade, load
from research.hq_reviews.r56.results.sol_1.run import write_outputs
from research.hq_reviews.r56.results.sol_1.study import calculate


class CycleTests(unittest.TestCase):
    def test_partial_sale_with_common_terminal_mark(self):
        cycle = Cycle("X", "X", 110, Trade(0, 10, 100), Trade(10, -4, 120), 6)
        row = decompose(cycle, 100_000_000, 110_000_000, 100_000_000)
        self.assertEqual((row["total_bought_shares"], row["total_sold_in_cycle_shares"]), (10, 10))
        self.assertEqual((row["retained_twice_micro"], row["closed_at_mark_micro"]), (13_200_000, 8_800_000))
        self.assertEqual((row["reprice_buys_micro"], row["reprice_sales_micro"]), (-1_000_000, 400_000))
        self.assertEqual(row["cycle_micro"], 21_400_000)
        self.assertEqual(row["retained_turnover"], Fraction(12_600_000, 100_000_000))

    def test_missing_mark_on_previously_closed_lot_preserves_both_legs(self):
        cycle = Cycle("X", None, None, Trade(0, 10, 100), Trade(10, -10, 120), 0)
        row = decompose(cycle, 100_000_000, 110_000_000, 100_000_000)
        self.assertEqual(row["closure"], "FULL")
        self.assertEqual((row["closed_without_mark_buy_micro"], row["closed_without_mark_sell_micro"]),
                         (10_000_000, 12_000_000))
        self.assertEqual((row["exit_micro"], row["cycle_micro"]), (0, 22_000_000))
        self.assertIsNone(row["reprice_buys_micro"])
        self.assertIsNone(row["reprice_sales_micro"])


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dates, cls.days, cls.trades, cls.terminal, cls.marks = load(ROOT)
        cls.tables = calculate(cls.dates, cls.days, cls.trades, cls.terminal, cls.marks)
        cls.turnover = {(x["model"], x["fee_bp"]): x for x in cls.tables["turnover.csv"]}

    def test_denominators_and_single_exit_fee(self):
        self.assertEqual(len(self.turnover), 18)
        for (model, fee), row in self.turnover.items():
            end = self.days[model, fee, LAST]
            v1, v2 = (self.days[model, fee, day].nav + fee * sum(fill.nominal // 10_000 for fill in
                                                              self.trades[model, day].values()) for day in EXECUTIONS)
            self.assertEqual((row["first_pre_micro"], row["second_pre_micro"]), (v1, v2))
            self.assertEqual(row["before"], Fraction(row["first_micro"], v1) + Fraction(row["second_micro"], v2))
            self.assertEqual(row["extra"], Fraction(end.equity, end.nav))
            self.assertEqual(row["after"], row["before"] + row["extra"])
            self.assertEqual(row["nav_after_exit_assessment_micro"], end.nav - fee * (end.equity // 10_000))
            self.assertEqual(row["status"], end.status)
        self.assertEqual([self.turnover[m, 50]["status"] for m in MODELS], ["PRO_FORMA", "FIXED", "PRO_FORMA"])

    def test_pair_midpoint_decomposition_and_reversal(self):
        issues = self.tables["pair_issues.csv"]
        sources = self.tables["pair_sources.csv"]
        for row in self.tables["turnover_pairs.csv"]:
            l, r = (self.turnover[name, row["fee_bp"]] for name in row["pair"].split("-"))
            self.assertEqual(row["reversal"], row["pair"] in {"B-H", "B-M"})
            self.assertEqual(row["after"], l["after"] - r["after"])
            self.assertEqual(row["after"] - row["before"], row["extra"])
            same = [v for v in issues if (v["pair"], v["fee_bp"]) == (row["pair"], row["fee_bp"])]
            same_groups = [v for v in sources if (v["pair"], v["fee_bp"]) == (row["pair"], row["fee_bp"])]
            self.assertEqual(sum(v["extra_difference"] for v in same), row["extra"])
            self.assertEqual(sum(v["extra_difference"] for v in same_groups), row["extra"])
            self.assertEqual(same, sorted(same, key=lambda x: (-abs(x["extra_difference"]), x["security_id"])))
            for v in same:
                lhs = Fraction(v["left_exit_micro"], l["nav_mark_micro"])
                rhs = Fraction(v["right_exit_micro"], r["nav_mark_micro"])
                self.assertEqual(v["nominal_effect"] + v["denominator_effect"], lhs - rhs)
            if row["pair"] == "B-M" and row["fee_bp"] == 10:
                self.assertEqual(row["top3_symbols"], "FE RSG DGX")

    def test_exact_enclosures_cover_between_grid_rates(self):
        for row in self.tables["ordering_bounds.csv"]:
            l, r = row["pair"].split("-")
            l0, r0 = self.turnover[l, 0], self.turnover[r, 0]
            self.assertEqual(row["reversal_everywhere"], row["pair"] in {"B-H", "B-M"})
            self.assertGreater(row["before_low"], 0)
            self.assertTrue(row["after_high"] < 0 if row["reversal_everywhere"] else row["after_low"] > 0)
            for rate in (Fraction(1, 3), Fraction(41, 5), Fraction(215, 7), Fraction(499, 10)):
                a = []
                e = []
                for book in (l0, r0):
                    u1, u2 = book["first_micro"] // 10_000, book["second_micro"] // 10_000
                    a.append(book["first"] + Fraction(book["second_micro"], book["second_pre_micro"] - rate * u1))
                    e.append(Fraction(book["exit_micro"], book["nav_mark_micro"] - rate * (u1 + u2)))
                before, after = a[0] - a[1], a[0] - a[1] + e[0] - e[1]
                self.assertTrue(row["before_low"] <= before <= row["before_high"])
                self.assertTrue(row["after_low"] <= after <= row["after_high"])

    def test_all_cycle_amounts_balance_and_normalized_groups_match(self):
        for model in MODELS:
            for fee in FEES:
                key = model, fee
                rows = [r for r in self.tables["cycle_issues.csv"] if (r["model"], r["fee_bp"]) == key]
                totals = next(r for r in self.tables["cycle_totals.csv"] if (r["model"], r["fee_bp"]) == key)
                self.assertTrue(all(r["total_bought_shares"] == r["total_sold_in_cycle_shares"] for r in rows))
                self.assertEqual(sum(r["cycle_micro"] for r in rows), totals["cycle_micro"])
                self.assertEqual(totals["retained_twice_micro"], 2 * self.turnover[key]["exit_micro"])
                self.assertEqual(sum(totals[k] for k in ("retained_turnover", "full_sales_turnover",
                                                        "partial_sales_turnover")), self.turnover[key]["after"])
        boosted = next(r for r in self.tables["cycle_totals.csv"] if (r["model"], r["fee_bp"]) == ("B", 10))
        self.assertEqual((boosted["full_closures"], boosted["partial_closures"]), (5, 1))

    def test_terminal_concentration_keeps_earlier_days(self):
        records = self.tables["terminal_concentration.csv"]
        self.assertTrue(all(x["count_above10"] == 0 and x["exit_nominal_of_issues_above10_micro"] == 0 for x in records))
        row = next(r for r in records if (r["model"], r["fee_bp"]) == ("B", 10))
        self.assertEqual((row["largest_symbol"], row["earlier_days_above80"]), ("RSG", 6))

    def test_missing_inputs_are_rejected(self):
        with TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, "отсутствует закрепленный вход"):
                load(Path(work).resolve())

    def test_svg_and_byte_for_byte_repeat_with_stop_and_unknown(self):
        output = HERE / "output"
        receipt = json.loads((output / "receipt.json").read_bytes())
        self.assertEqual((receipt["submission"], receipt["real_exit_execution"], receipt["spendable_cash"]),
                         ("STOP", "UNKNOWN", "UNKNOWN"))
        self.assertEqual(receipt["output_rows"], {name: len(rows) for name, rows in self.tables.items()})
        image = build_chart(self.tables["turnover_pairs.csv"])
        self.assertEqual(ET.fromstring(image).attrib["role"], "img")
        with TemporaryDirectory() as work:
            dest = Path(work) / "out"
            write_outputs(dest, self.tables, receipt, image)
            self.assertEqual({p.name for p in dest.iterdir()}, {p.name for p in output.iterdir()})
            for path in dest.iterdir():
                self.assertEqual(path.read_bytes(), (output / path.name).read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
