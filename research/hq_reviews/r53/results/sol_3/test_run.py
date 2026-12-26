import unittest
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from figure import write_figure
from run import (
    END, ENTRY, EARNED, HERE, JAN, PAID, PRICE, WRONG, Sources, coverage, event_subset_tables,
    income_at, income_tables, load_inputs, observations, pinball, robustness_tables, score_tables,
)

ROOT = HERE.parents[4]


class R53Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets, cls.holdings, cls.quantiles = load_inputs(Sources(ROOT))
        cls.income, cls.event_money, cls.checkpoints, cls.wrong = income_tables(cls.assets, cls.holdings)
        cls.detail, cls.coverage, cls.scores = score_tables(cls.assets, cls.quantiles)
        cls.events, cls.masks, cls.series, cls.metrics = event_subset_tables(cls.assets, cls.holdings, cls.quantiles)
        cls.bounds, cls.pivots, cls.deltas = robustness_tables(cls.events, cls.series, cls.metrics)

    def test_income_at_two_closes_and_no_double_count(self):
        rows = {(r["model"], r["date"]): r for r in self.income}
        self.assertEqual(len(rows), 8)
        for model, earned, paid_end in (
            ("H", 171_120_000, 99_200_000), ("B", 93_020_000, 20_480_000), ("M", 172_970_000, 100_430_000),
        ):
            jan, end = rows[model, JAN], rows[model, END]
            self.assertEqual((jan["earned_micro"], jan["paid_micro"]), (earned, 20_480_000))
            self.assertEqual((end["earned_micro"], end["paid_micro"]), (earned, paid_end))
            self.assertEqual(end["open_micro"] - jan["open_micro"], jan["paid_micro"] - end["paid_micro"])
        for row in self.income:
            self.assertEqual(row["earned_micro"], row["paid_micro"] + row["open_micro"])
        self.assertEqual(len(self.event_money), 40)
        lnt = next(a for a in self.assets if a.symbol == "LNT")
        self.assertEqual(self.holdings["I", lnt.sid].shares, Fraction(500_000, lnt.entry_cents))
        self.assertEqual(income_at(lnt, END).open, 380_000)

    def test_entry_boundary_and_effect_of_erroneously_adding_syy(self):
        asset = next(a for a in self.assets if a.symbol == "SYY")
        self.assertEqual(asset.ex, ENTRY)
        self.assertEqual(income_at(asset, END).earned, 0)
        self.assertEqual(income_at(asset, END, True).paid, 450_000)
        selected = {r["model"]: r["wrong_nav_delta_micro"] for r in self.wrong if r["date"] == END}
        self.assertEqual((selected["H"], selected["B"], selected["M"]), (42_750_000, 0, 40_500_000))
        self.assertEqual(self.series[-1]["H-M"] + selected["H"] - selected["M"], 1_106_911)
        i = self.assets.index(asset)
        cases = observations(self.assets)
        self.assertEqual(cases[WRONG][i] - cases[EARNED][i], Fraction(45, 8466))

    def test_exact_pinball_and_interval_endpoints(self):
        self.assertEqual(self.quantiles["HIST"][0][0], Fraction.from_float(-0.11334592732525828))
        alpha = Fraction(1, 20)
        self.assertEqual(pinball(Fraction(-2), Fraction(-1), alpha), Fraction(19, 20))
        self.assertEqual(pinball(Fraction(0), Fraction(-1), alpha), alpha)
        self.assertEqual(pinball(Fraction(0), Fraction(0), alpha), 0)
        nodes = (Fraction(-1), Fraction(0), Fraction(1))
        self.assertEqual((coverage(nodes[0], nodes), coverage(nodes[2], nodes)), ("INSIDE", "INSIDE"))

    def test_payx_changes_only_one_issuer_level_and_not_interval_coverage(self):
        rows = [r for r in self.detail if r["case"] in (PRICE, PAID)]
        for field in ("ml_sign_change_vs_y", "loss_advantage_change_vs_y"):
            self.assertEqual([(r["case"], r["symbol"], r["level"]) for r in rows if r[field]],
                             [(PRICE, "PAYX", "Q50"), (PAID, "PAYX", "Q50")])
        self.assertFalse(any(r["hist_sign_change_vs_y"] for r in rows))
        self.assertFalse(any(r["changed"] for r in self.coverage))
        realized = [r for r in self.coverage if r["case"] == EARNED]
        self.assertEqual(sum(r["forecast"] == "HIST" and r["coverage"] == "INSIDE" for r in realized), 15)
        self.assertEqual(sum(r["forecast"] == "ML" and r["coverage"] == "INSIDE" for r in realized), 11)

    def test_all_mask_bounds_and_pivots(self):
        self.assertEqual([a.symbol for a in self.events], ["DG", "VZ", "LNT", "PAYX"])
        self.assertEqual(len(self.masks), 16)
        for r in self.bounds:
            metric, unit = r["metric"], r["unit"]
            base = self.series[0][metric]
            increments = [self.series[1 << bit][metric] - base for bit in range(4)]
            for mask, outcome in enumerate(self.series):
                self.assertEqual(outcome[metric], base + sum(x for bit, x in enumerate(increments) if mask & (1 << bit)))
            self.assertEqual(r[f"minimum_{unit}"], base + sum(x for x in increments if x < 0))
            self.assertEqual(r[f"maximum_{unit}"], base + sum(x for x in increments if x > 0))
        changed = {(r["metric"], r["symbol"], r["strict_flip_backgrounds"]) for r in self.pivots if r["change_backgrounds"]}
        self.assertEqual(changed, {("H-M", "VZ", 8), ("LOSS_Q50", "PAYX", 8)})
        self.assertEqual((self.series[0]["H-M"], self.series[2]["H-M"], self.series[15]["H-M"]),
                         (706_911, -523_089, -1_143_089))
        self.assertTrue(all(r["LOSS_ALL"] > 0 for r in self.series))

    def test_figure_contains_both_scales_and_is_reproducible(self):
        with TemporaryDirectory() as directory:
            first, second = (Path(directory) / f"{n}.svg" for n in ("first", "second"))
            for path in (first, second):
                write_figure(path, self.deltas, self.series[0], self.series[-1])
            self.assertEqual(first.read_bytes(), second.read_bytes())
            svg = ElementTree.parse(first).getroot()
            self.assertEqual(svg.attrib["viewBox"], "0 0 1060 489")
            text = " ".join(svg.itertext())
            for value in ("USD", "б.п.", "LNT", "+1,4762", "-1,4785", "-1,23"):
                self.assertIn(value, text)


if __name__ == "__main__":
    unittest.main()
