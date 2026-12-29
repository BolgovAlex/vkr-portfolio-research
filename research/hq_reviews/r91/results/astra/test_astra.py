"""Проверки дат, точных отношений и всех односторонних сдвигов"""

import csv
import json
import re
import sys
import tempfile
import unittest
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from math import prod
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from archive import Calendar, MODELS, PAIRS, SCREEN, WINDOWS, YEARS, calendar, load, usd
from cuts import nearest, sensitivity
from growth import bp, interaction, ranking, sign, windows
from run import run


def synthetic(values):
    n = len(values)-1
    dates = tuple(f"2021-01-{i+1:02d}" for i in range(n+1))
    return Calendar("2021", dates, {"B": tuple(map(Q, values)), "H": (Q(1),)*(n+1)},
                    {str(i): (i, i+1) for i in range(n)}, tuple(range(-1, n)))


def unique(rows, **fields):
    result, = (r for r in rows if all(r[k] == v for k, v in fields.items()))
    return result


class ExactCases(unittest.TestCase):
    def test_exact_usd(self):
        for value in ("0", "100000", "-0.029184", "501.571947", "3/8", "17/125", "1/10000000000"):
            self.assertEqual(Q(usd(Q(value))), Q(value))
        with self.assertRaisesRegex(ValueError, "STOP"):
            usd(Q(1, 3))

    def test_rounding_is_not_a_tie(self):
        delta = Q(1, 10**65)
        self.assertEqual(format(bp(1+delta), ".15f"), "0.000000000000000")
        self.assertGreater(bp(1+delta), 0)
        record, _ = nearest(synthetic([1, 1-delta, 1+delta]), "B-H", "DROP_LAST")
        self.assertEqual((record["dropped"], record["ties"]), (1, 0))

    def test_tie_before_reversal(self):
        info, rows = nearest(synthetic([1, 2, 3, 2]), "B-H", "DROP_FIRST")
        self.assertEqual([x["result"] for x in rows], ["TIE", "OPPOSITE"])
        self.assertEqual((info["first_change"], info["first_tie"], info["dropped"]), (1, 1, 2))
        self.assertEqual((info["period"], info["next_period"]), (1, 2))
        self.assertEqual(info["previous_ratio"], 1)
        self.assertEqual(info["remaining"], 1)

    def test_no_reversal_despite_tie(self):
        info, rows = nearest(synthetic([3, 2, 3, 1]), "B-H", "DROP_LAST")
        self.assertEqual(info["status"], "NO_REVERSAL")
        self.assertEqual(info["first_tie"], 1)
        self.assertIsNone(info["dropped"])
        self.assertEqual([r["result"] for r in rows], ["TIE", "SAME"])

    def test_original_tie_and_single_transition(self):
        info, rows = nearest(synthetic([2, 1, 2]), "B-H", "DROP_FIRST")
        self.assertEqual(info["status"], "FULL_TIE")
        self.assertEqual(rows[0]["result"], "FROM_TIE")
        self.assertIsNone(info["dropped"])
        short, path = nearest(synthetic([1, 2]), "B-H", "DROP_LAST")
        self.assertEqual((short["status"], path), ("NO_VALID_CUT", []))

    def test_nonmonotone_scan(self):
        info, rows = nearest(synthetic([2, 1, 3, 1, 4]), "B-H", "DROP_LAST")
        self.assertEqual([r["result"] for r in rows], ["OPPOSITE", "SAME", "OPPOSITE"])
        self.assertEqual((info["dropped"], info["opposite"]), (1, 2))
        self.assertEqual(info["previous_cut"], info["original"])

    def test_interactions_and_order(self):
        self.assertEqual(interaction(Q(2, 3), Q(3, 2)), "EXACT_CANCEL")
        self.assertEqual(interaction(Q(2, 3), Q(5, 4)), "PARTIAL_OFFSET")
        self.assertEqual(interaction(Q(2), Q(2)), "REINFORCE")
        self.assertEqual(interaction(Q(1), Q(1)), "BOTH_ZERO")
        self.assertEqual(interaction(Q(2), Q(1)), "ONE_ZERO")
        self.assertEqual(ranking(dict(H=2, B=2, M=1)), "H=B>M")
        with self.assertRaisesRegex(ValueError, "STOP"):
            bp(Q(0))


class ThreeStarts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cals = load(ROOT)
        cls.screen, cls.ratios, cls.orders, cls.bridges, cls.info, cls.trace = [], [], [], [], [], []
        for cal in cls.cals:
            for dest, rows in zip((cls.screen, cls.ratios, cls.orders, cls.bridges), windows(cal)):
                dest.extend(rows)
            events, paths = sensitivity(cal)
            cls.info.extend(events)
            cls.trace.extend(paths)

    def test_calendar_and_shared_dates(self):
        self.assertEqual([c.transitions for c in self.cals], [252, 253, 252])
        for cal in self.cals:
            self.assertEqual(tuple(sorted(set(cal.period))), tuple(range(-1, 13)))
            self.assertEqual(cal.period[0], -1)
            for i in range(13):
                a, b = cal.windows[str(i)]
                self.assertEqual(cal.period[a+1:b+1], (i,)*(b-a))
        for prev, current in zip(self.cals, self.cals[1:]):
            self.assertEqual(prev.dates[-1], current.dates[0])
            self.assertNotEqual(prev.nav["B"][-1], current.nav["B"][0])
            self.assertEqual(current.nav["B"][0], 100000)
        self.assertEqual(self.cals[1].dates[-1], "2020-12-31")

    def test_loss_of_archive_row_and_wrong_boundary(self):
        cal = self.cals[0]
        nav = {(cal.year, m): dict(zip(cal.dates, cal.nav[m])) for m in MODELS}
        schedule = {}
        for n in range(13):
            i, j = cal.windows[str(n)]
            for m in MODELS:
                schedule[cal.year, n, m] = dict(start=cal.dates[i], end=cal.dates[j], transitions=j-i,
                                                start_usd=cal.nav[m][i], end_usd=cal.nav[m][j])
        self.assertEqual(calendar(cal.year, schedule, nav).dates, cal.dates)
        schedule[cal.year, 2, "B"]["transitions"] += 1
        with self.assertRaisesRegex(ValueError, "STOP"):
            calendar(cal.year, schedule, nav)
        schedule[cal.year, 2, "B"]["transitions"] -= 1
        for m in MODELS:
            del nav[cal.year, m][cal.dates[5]]
        with self.assertRaisesRegex(ValueError, "STOP"):
            calendar(cal.year, schedule, nav)

    def test_order_and_growth(self):
        self.assertEqual([r["growth_order"] for r in self.orders if r["window"] in ("YEAR", "CORE")],
                         ["H>M>B", "H>M>B", "B>H>M", "B>H>M", "H>M>B", "H>M>B"])
        self.assertEqual(Counter(x["edge_interaction"] for x in self.bridges),
                         {"PARTIAL_OFFSET": 6, "REINFORCE": 3})
        self.assertEqual(Counter(x["core_edges_interaction"] for x in self.bridges),
                         {"PARTIAL_OFFSET": 1, "REINFORCE": 8})
        for r in self.bridges:
            self.assertEqual(r["year_ratio"], r["opening_ratio"]*r["core_ratio"]*r["tail_ratio"])
            self.assertEqual(r["year_sign"], r["core_sign"])
            self.assertEqual(r["year_sign"], r["without_opening_sign"])
            self.assertEqual(r["year_sign"], r["without_tail_sign"])
            self.assertNotEqual(r["edges_ratio"], 1)

    def test_independent_daily_products_and_dollar_changes(self):
        for cal in self.cals:
            for row in (r for r in self.ratios if r["year"] == cal.year):
                i, j = cal.windows[row["window"]]
                a, b = [cal.nav[m] for m in row["pair"].split("-")]
                ratio = prod(a[t]*b[t-1]/(a[t-1]*b[t]) for t in range(i+1, j+1))
                gap = sum((a[t]-a[t-1])-(b[t]-b[t-1]) for t in range(i+1, j+1))
                self.assertEqual((row["ratio"], row["change_gap_sign"]), (ratio, sign(gap)))
                s = unique(self.screen, year=cal.year, window=row["window"], pair=row["pair"])
                self.assertEqual(s["change_gap_usd"], gap)
                self.assertEqual(s["end_gap_usd"]-s["start_gap_usd"], gap)
                with localcontext() as ctx:
                    ctx.prec = 70
                    logs = [Decimal(x.numerator).ln()-Decimal(x.denominator).ln()
                            for x in (a[j], a[i], b[j], b[i])]
                    ref = 10000*(logs[0]-logs[1]-logs[2]+logs[3])
                    self.assertLess(abs(s["diff_bp"]-ref), Decimal("1e-60"))

    def test_dollars_and_growth_can_disagree(self):
        tail = unique(self.screen, year="2021", window="12", pair="H-M")
        self.assertEqual(tail["start_gap_usd"], Q("105396.644041")-Q("104895.072094"))
        self.assertEqual(tail["end_gap_usd"], Q("112646.539041")-Q("112116.862094"))
        self.assertEqual(tail["change_gap_usd"], Q("28.105"))
        self.assertEqual(format(tail["diff_bp"], ".9f"), "-0.570538444")
        self.assertEqual(sum(r["growth_sign"]*r["change_gap_sign"] < 0 for r in self.ratios), 2)

    def test_all_fixed_boundary_cuts(self):
        self.assertEqual((len(self.info), len(self.trace)), (18, 4524))
        self.assertEqual(Counter(r["result"] for r in self.trace), {"SAME": 3765, "OPPOSITE": 759})
        for event in self.info:
            cal = next(c for c in self.cals if c.year == event["year"])
            a, b = [cal.nav[m] for m in event["pair"].split("-")]
            rows = [r for r in self.trace if all(r[f] == event[f] for f in ("year", "pair", "direction"))]
            self.assertEqual([x["dropped"] for x in rows], list(range(1, cal.transitions)))
            opposite = []
            for row in rows:
                i = cal.dates.index(row["start"])
                j = cal.dates.index(row["end"])
                self.assertTrue(i < j)
                if event["direction"] == "DROP_FIRST":
                    self.assertEqual((i, j), (row["dropped"], cal.transitions))
                else:
                    self.assertEqual((i, j), (0, cal.transitions-row["dropped"]))
                cross = a[j]*b[i]-a[i]*b[j]
                self.assertEqual(sign(cross), row["growth_sign"])
                if sign(cross)*event["full_sign"] < 0:
                    opposite.append(row["dropped"])
                self.assertEqual(row["retained_ratio"]*row["removed_ratio"], event["full_ratio"])
            self.assertEqual(event["dropped"], min(opposite, default=None))
            self.assertEqual(event["opposite"], len(opposite))

    def test_exact_first_reversals(self):
        expected = [74, 250, None, 30, 27, 250, 55, 53, 103, 102, 69, 57, 112, 250, 49, 210, 26, 102]
        self.assertEqual([x["dropped"] for x in self.info], expected)
        self.assertEqual(sum(r["closest_either"] for r in self.info), 9)
        for hit in self.info:
            if hit["status"] == "NO_REVERSAL":
                self.assertEqual((hit["year"], hit["pair"], hit["direction"]), ("2019", "H-M", "DROP_FIRST"))
                self.assertGreater(hit["prior_weakest_ratio"], 1)
                self.assertEqual(hit["prior_checked"], 251)
            else:
                self.assertTrue(hit["period_start"] < hit["cut"] <= hit["period_end"])
                self.assertTrue(1 <= hit["period"] <= 11)
                self.assertEqual(hit["prior_checked"], hit["dropped"]-1)
                self.assertLess((hit["retained_ratio"]-1)*(hit["previous_ratio"]-1), 0)

    def test_screen_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"run"
            run(ROOT, out)
            data = (out/"screen.csv").read_bytes()
            self.assertNotIn(b"\r", data)
            self.assertTrue(data.endswith(b"\n"))
            reader = csv.DictReader(data.decode("utf-8").splitlines())
            self.assertEqual(tuple(reader.fieldnames or ()), SCREEN)
            actual = list(reader)
            expected = [(y, w, p) for y in YEARS for w in WINDOWS for p in PAIRS]
            self.assertEqual([(r["year"], r["window"], r["pair"]) for r in actual], expected)
            self.assertEqual(len(actual), 135)
            for row, ref in zip(actual, self.screen):
                for f in SCREEN[5:8]:
                    self.assertRegex(row[f], r"^-?\d+\.\d{15}$")
                    self.assertEqual(row[f], format(ref[f], ".15f"))
                for f in SCREEN[8:]:
                    self.assertRegex(row[f], r"^-?\d+(\.\d+)?$")
                    self.assertEqual(Q(row[f]), ref[f])
            self.assertEqual(json.loads((out/"summary.json").read_text())["ties"], 0)
            for link in re.findall(r"\]\(([^)]+)\)", (out/"section.md").read_text()):
                self.assertTrue((out/link).is_file())
