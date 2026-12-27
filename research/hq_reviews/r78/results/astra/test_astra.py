"""Проверки схемы, строгих границ и независимое суммирование логарифмов"""

from collections import defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import itertools
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import run
import report


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = HERE.parents[4]
        cls.grid, cls.daily = run.load(root)
        cls.summary, cls.rows, cls.blocks, cls.bounds, cls.shifts = run.outputs(root)
        cls.estimates = {(m["scope"], m["pair"]): m for m in cls.summary["estimates"]}
        # Независимый расчет в логарифмах четырех оценок, до округления
        with localcontext() as ctx:
            ctx.prec = 120
            nav = {(r["year"], r["model"], r["date"]): D(r["nav_usd"]) for r in cls.daily}
            cls.oracle = {}
            cls.goal = D("1.005").ln()*10000/12
            for r in cls.grid:
                if r["kind"] != "complete":
                    continue
                y = r["year"]
                g = {m: nav[y, m, r["end"]].ln()-nav[y, m, r["start"]].ln() for m in "BHM"}
                for x, z in (("B", "M"), ("B", "H"), ("H", "M")):
                    cls.oracle[y, int(r["i"]), x+"-"+z] = (g[x]-g[z])*10000

    def test_calendar(self):
        self.assertEqual(len(self.rows), 99)
        self.assertEqual(len(self.daily), 2280)
        self.assertEqual(set(self.oracle), {(r["year"], r["i"], r["pair"]) for r in self.rows})
        for year, target in zip(run.YEARS, (231, 231, 230)):
            events = [r for r in self.rows if r["year"] == year and r["pair"] == "B-M"]
            self.assertEqual([r["i"] for r in events], list(range(1, 12)))
            self.assertEqual(sum(r["sessions"] for r in events), target)
            self.assertTrue(all(x["end"] == y["start"] for x, y in zip(events, events[1:])))
            self.assertEqual(events[0]["start"], self.summary["sessions"][year]["from_date"])

    def test_gap_duplicate_and_nonpositive(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN календарь"):
            run.aligned(self.grid, self.daily[:10]+self.daily[11:])
        with self.assertRaisesRegex(ValueError, "STOP ключ"):
            run.aligned(self.grid, self.daily+[self.daily[10]])
        for v in ("0", "-1"):
            with self.assertRaisesRegex(ValueError, "STOP логарифм"):
                run.aligned(self.grid, [dict(self.daily[0], nav_usd=v)]+self.daily[1:])
        with self.assertRaisesRegex(ValueError, "UNKNOWN нет интервала"):
            run.aligned(self.grid[:3]+self.grid[4:], self.daily)

    def test_period_ratios_and_contributions(self):
        for row in self.rows:
            truth = self.oracle[row["year"], row["i"], row["pair"]]
            self.assertEqual(row["d_bp"], f"{truth:.9f}")
            self.assertEqual(row["year_contribution_bp"], f"{truth/11:.9f}")
            self.assertEqual(row["equal_contribution_bp"], f"{truth/33:.9f}")
            self.assertEqual(row["at_least"], int(truth >= self.goal))

    def test_estimates_and_extremes(self):
        for (scope, pair), row in self.estimates.items():
            ds = [x for (y, i, k), x in self.oracle.items() if k == pair and scope in (y, "EQUAL")]
            n = len(ds)
            self.assertEqual(row["mean_bp"], f"{sum(ds)/n:.9f}")
            self.assertEqual(row["positives"], sum(x > 0 for x in ds))
            self.assertEqual(row["at_least"], sum(x >= self.goal for x in ds))
            self.assertEqual(Q(row["pos_share"]), Q(row["positives"], n))
            self.assertEqual(Q(row["at_least_share"]), Q(row["at_least"], n))
            self.assertEqual(row["strongest"][0]["contribution_bp"], f"{max(ds)/n:.9f}")
            self.assertEqual(row["weakest"][0]["contribution_bp"], f"{min(ds)/n:.9f}")

    def test_primary_mean_vs_majority(self):
        a = self.estimates["EQUAL", "B-M"]
        self.assertEqual((a["positives"], a["at_least"], a["n"]), (17, 17, 33))
        self.assertEqual((a["mean_sign"], a["majority_sign"]), (-1, 1))
        self.assertEqual(a["mean_bp"], "-0.289377183")
        self.assertEqual(a["first"]["strict_flip"]["blocks"], ["1", "5", "6", "8", "10"])
        self.assertEqual(a["first"]["goal_change"]["blocks"], ["1", "5", "6", "8"])
        self.assertEqual(a["ordinal_extremes"]["strongest"][0]["i"], 11)
        self.assertEqual(a["ordinal_extremes"]["weakest"][0]["i"], 6)

    def test_integer_threshold(self):
        self.assertEqual(run.test_threshold(Q(201, 200), 12), 0)
        self.assertEqual(run.test_threshold(Q(201, 200)**2, 24), 0)
        # Почти равные значения различимы даже при совпадающем печатном округлении
        for direction in [-1, 1]:
            ratio = Q(201, 200)+direction*Q(1, 10**120)
            self.assertEqual(run.test_threshold(ratio, 12), direction)
        self.assertEqual(run.test_threshold(Q(1), 1), -1)
        with self.assertRaises(ValueError):
            run.test_threshold(Q(1), 0)

    def test_zero_and_exact_goal_events(self):
        self.assertEqual(run.events(1, 0), "EQUALITY")
        self.assertEqual(run.events(-1, 1), "STRICT_FLIP")
        self.assertEqual(run.events(0, 0), "SAME")
        data = {(y, i): Q(1) for y in run.YEARS for i in run.NUMBERS}
        data["2019", 1] = Q(201, 200)**2
        cases, bounds, first = run.sensitivity("EQUAL", "B-M", data, dict(mean_sign=1, threshold_sign=-1))
        self.assertIsNone(first["strict_flip"])
        self.assertEqual(first["zero"], dict(length=1, blocks=["1"]))
        self.assertEqual(first["goal_tie"], dict(length=3, blocks=[f"{i}-{i+2}" for i in range(2, 10)]))
        self.assertEqual(first["goal_change"], first["goal_tie"])
        self.assertEqual(first["strict_goal_flip"]["length"], 4)
        self.assertEqual(bounds[0]["max_blocks"], "2 3 4 5 6 7 8 9 10 11")
        self.assertEqual(len(cases), 65)

    def test_all_blocks_against_direct_sums(self):
        self.assertEqual(len(self.blocks), 780)
        for block in self.blocks:
            k = block["pair"]
            keep = [x for (y, i, pair), x in self.oracle.items()
                    if block["scope"] in ("EQUAL", y) and pair == k
                    and (i < block["first"] or i > block["last"])]
            n = len(keep)
            self.assertEqual(n, block["n"])
            self.assertEqual(n, (11-block["length"])*(3 if block["scope"] == "EQUAL" else 1))
            mean = sum(keep)/n
            self.assertEqual(block["mean_bp"], f"{mean:.9f}")
            self.assertEqual(block["mean_sign"], (mean > 0)-(mean < 0))
            self.assertEqual(block["threshold_sign"], (mean > self.goal)-(mean < self.goal))

    def test_bounds_and_all_attaining_blocks(self):
        groups = defaultdict(list)
        for block in self.blocks:
            groups[block["scope"], block["pair"], block["length"]].append(block)
        self.assertEqual(len(groups), 120)
        self.assertEqual(len(self.bounds), 120)
        for r in self.bounds:
            raw = groups[r["scope"], r["pair"], r["length"]]
            self.assertEqual(len(raw), 12-r["length"])
            for side, fn in (("min", min), ("max", max)):
                goal = fn(Q(b["retained_ratio"]) for b in raw)
                winners = [b for b in raw if Q(b["retained_ratio"]) == goal]
                self.assertEqual(winners[0]["mean_bp"], r[side+"_bp"])
                self.assertEqual([b["block"] for b in winners], r[side+"_blocks"].split())

    def test_shortest_all_pairs(self):
        for scope, pair in itertools.product(run.SCOPES, run.PAIRS):
            m = self.estimates[scope, pair]
            group = [r for r in self.blocks if r["scope"] == scope and r["pair"] == pair]
            for label, check in [
                ("strict_flip", lambda v: v["mean_sign"]*m["mean_sign"] < 0),
                ("goal_change", lambda v: (m["threshold_sign"] < 0) != (v["threshold_sign"] < 0)),
                ("zero", lambda v: not v["mean_sign"]),
                ("goal_tie", lambda v: not v["threshold_sign"]),
                ("strict_goal_flip", lambda v: v["threshold_sign"]*m["threshold_sign"] < 0),
            ]:
                hits = [v for v in group if check(v)]
                expected = None
                if hits:
                    length = min(v["length"] for v in hits)
                    expected = dict(length=length, blocks=[v["block"] for v in hits if v["length"] == length])
                self.assertEqual(m["first"][label], expected)

    def test_decomposition(self):
        self.assertEqual(len(self.shifts), 260)
        for r in self.shifts:
            for prefix in ("", "change_"):
                residual = D(r[prefix+"B_M_bp"])-D(r[prefix+"B_H_bp"])-D(r[prefix+"H_M_bp"])
                self.assertLessEqual(abs(residual), D("0.000000001"))

    def test_graph_and_section(self):
        chart = report.figure_data(self.summary, self.bounds)
        self.assertEqual(len(chart), 4)
        image = ElementTree.fromstring(report.figure(chart, self.summary["threshold_bp"]))
        self.assertEqual(len(image.findall(".//{*}circle")), 4)
        text = report.section(self.summary, self.rows, self.shifts)
        for value in ("17 из 33", "−0,289", "4,156284593", "01.04.2020", "figure.svg"):
            self.assertIn(value, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
