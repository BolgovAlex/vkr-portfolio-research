"""Точные проверки на копиях входов, искусственных формах и архивной сетке"""

import csv
import json
import sys
import tempfile
import unittest
from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
SHARED = ROOT / "research/hq_reviews/r90/shared"
sys.path.insert(0, str(HERE))

from attribution import (FIELDS, KEY, PAIRS, VARIABLE, YEARS, Form, decimal,
                         key, linear, load, log_factor, read, variable_id, variation)
from evidence import axes, cells, enrich_counts, flip_bounds, replay_means
from geometry import attainable, sign, signs, symbol
from run import run, telescoping
from study import COMPARISONS, certified_factor, means_and_bounds, period_tables


def one(rows, **fields):
    value, = (r for r in rows if all(r[k] == v for k, v in fields.items()))
    return value


def assignment(row):
    return {name: Q(x) for name, x in json.loads(row["z"]).items()}


class Cases(unittest.TestCase):
    def test_quantity_before_price(self):
        x = dict(q_B=3, q_H=5, entry_cents=None)
        self.assertEqual(variation(x, "B", "H", Q(60), Q(100)), 0)
        self.assertIsNone(variation(x, "B", "H", Q(61), Q(100)))
        x["q_B"] = x["q_H"] = 0
        self.assertEqual(variation(x, "B", "H", Q(61), Q(100)), 0)

    def test_undefined_object_and_zero(self):
        x = dict(status="UNKNOWN", entry_cents=Q(100), exit_cents=Q(110),
                 security_id="", first_problem="2019-01-03")
        self.assertIsNone(linear([x], [Q(1)]))
        self.assertEqual(linear([x], [Q(0)]), Form(Q()))
        self.assertIsNone(linear([x], [None]))

    def test_bounds_and_cancellation(self):
        a = Form(Q(2), {"x": Q(-2)})
        b = Form(Q(-3), {"x": Q(2)})
        self.assertEqual(a.ends(), ("-INF", Q(2)))
        self.assertEqual(a.add(b).ends(), (-1, -1))
        self.assertEqual(signs(a), {-1, 0, 1})
        self.assertEqual(signs(Form(Q(0), {"x": Q(-1)})), {-1, 0})
        self.assertEqual(signs(Form(Q(0))), {0})
        both = a.add(Form(Q(1), {"y": Q(2)}))
        self.assertEqual(both.ends(), ("-INF", "+INF"))

    def test_exact_strict_interval_and_rays(self):
        tiny = Q(1, 10**30)
        x = Form(Q(0), {"x": Q(1)})
        y = Form(tiny, {"x": Q(-1)})
        results = attainable([x, y, x.add(y)])
        self.assertEqual(set(results), {(0, 1, 1), (1, 1, 1), (1, 0, 1), (1, -1, 1)})
        self.assertTrue(0 < results[1, 1, 1]["x"] < tiny)
        collinear = Form(Q(-1), {"x": Q(1), "y": Q(-1)})
        self.assertEqual(set(attainable([collinear, collinear, collinear.times(2)])),
                         {(-1, -1, -1), (0, 0, 0), (1, 1, 1)})

    def test_log_factor(self):
        with localcontext() as ctx:
            ctx.prec = 80
            self.assertEqual(log_factor(Q(1, 4), Q(1, 4)), Decimal("0.8"))
            for a, b in ((Q(1, 10**19), Q()), (Q(-1, 4), Q(1, 3)), (Q(1, 8), Q(1, 9))):
                k = log_factor(a, b)
                self.assertGreater(k, 0)
                lo, hi = certified_factor(a, b)
                self.assertTrue(lo <= Q(k) <= hi)
                self.assertLess(abs(k-log_factor(b, a)), Decimal("1e-70"))
            with self.assertRaisesRegex(ValueError, "STOP"):
                log_factor(Q(-1), Q())

    def test_structure_fails_closed(self):
        # Удаляем и дублируем строку с доказанным нулевым количеством на временной копии
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for name in ("accounts.csv", "outside.csv"):
                (path/name).write_bytes((SHARED/name).read_bytes())
            source = (SHARED/"positions.csv").read_text().splitlines(keepends=True)
            self.assertTrue(source[1].strip().endswith(",0,0,0"))
            for changed in ([source[0], *source[2:]], [*source, source[1]]):
                (path/"positions.csv").write_text("".join(changed))
                with self.assertRaisesRegex(ValueError, "STOP"):
                    load(path)
            (path/"positions.csv").write_text("".join(source))
            (path/"outside.csv").write_text("")
            with self.assertRaisesRegex(ValueError, "STOP"):
                load(path)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with localcontext() as ctx:
            ctx.prec = 80
            cls.data = load(SHARED)
            (cls.rows, cls.points, cls.bounds, cls.logs, cls.coeff, cls.joint) = period_tables(cls.data)
            cls.means, cls.intervals, cls.counts, cls.cases = means_and_bounds(cls.rows, cls.points)
            cls.products = telescoping(cls.rows, cls.means)
            cls.flips = list(flip_bounds(cls.rows))
            enrich_counts(cls.counts, cls.rows, cls.joint)
            replay_means(cls.rows, cls.cases)

    def test_structure(self):
        self.assertEqual(len(self.data), 33)
        self.assertEqual(len(self.points), 99)
        self.assertEqual(len(self.coeff), 42)
        self.assertEqual(len({r["variable"] for r in self.coeff}), 14)
        self.assertEqual([x["pair"] for x in self.points], list(PAIRS)*33)
        self.assertEqual(sum(r["signal"] == "2021-08-31" for r in self.points), 3)
        self.assertEqual([sum(r[f] is not None for r in self.points) for f in FIELDS],
                         [99, 63, 63, 70, 99, 70])

    def test_manual_archive_example(self):
        r = one(self.points, year="2020", period=3, pair="B-H")
        self.assertEqual(key(r)[2:], ("2020-02-28", "2020-03-02", "2020-04-01"))
        n1, n2 = Q("101060.738842"), Q("99433.096012")
        observed = Q("95887.664166")/n1-Q("93789.270810")/n2
        fee = Q("21.944676")/n1-Q("19.985202")/n2
        share_gap = Q("35636.10")/n1-Q("40880.93")/n2
        rows = self.data[key(r)][1]
        m = sum(x["outcome"] for x in rows)/16
        moves = [sum(x["q_"+p] * ((x["exit_cents"]-x["entry_cents"])/100+x["accrued_usd"])
                     for x in rows) for p in "BH"]
        self.assertEqual(r["observed_diff"], observed)
        self.assertEqual(r["fee_diff"], fee)
        self.assertEqual(r["exposure"], share_gap*m)
        self.assertEqual(r["selection"], moves[0]/n1-moves[1]/n2-share_gap*m)
        self.assertEqual(r["selection"]+r["exposure"]-fee, observed)
        self.assertEqual(format(10000*observed, ".6f"), "55.722488")

    def test_first_hole(self):
        hm = one(self.rows, year="2019", period=2, pair="H-M")["forms"]
        bh = one(self.rows, year="2019", period=2, pair="B-H")["forms"]
        self.assertEqual(hm["residual"].point, 0)
        self.assertIsNone(hm["exposure"].point)
        self.assertIsNone(hm["selection"].point)
        self.assertEqual(hm["exposure"].slopes["2019.2.5"], -hm["selection"].slopes["2019.2.5"])
        self.assertEqual(bh["projected_diff"].slopes["2019.2.5"], Q("88.83")*116/Q("104039.286749"))
        self.assertIsNone(bh["residual"].point)
        self.assertIsNotNone(bh["observed_diff"].point)

    def test_direct_formula_all_periods(self):
        for r in self.rows:
            books, rows = self.data[key(r)]
            a, b = r["pair"].split("-")
            f = r["forms"]
            self.assertEqual(f["exposure"].add(f["selection"]), f["projected_diff"])
            self.assertEqual(f["net"].add(f["residual"]), f["observed_diff"])
            for candidate in (Q(-1), Q(), Q(7, 3)):
                prices = [v["outcome"] if v["outcome"] is not None else candidate for v in rows]
                z = {variable_id(v): 1+candidate for v in rows if v["outcome"] is None}
                gross = {p: sum(v["q_"+p]*v["entry_cents"]*y for y, v in zip(prices, rows))
                         / (100*books[p]["nav_start_usd"]) for p in (a, b)}
                self.assertEqual(gross[a]-gross[b], f["projected_diff"].value(z))
                self.assertEqual(r["gap"]*sum(prices)/16, f["exposure"].value(z))

    def test_all_supports(self):
        for p in PAIRS:
            observed = one(self.means, year="ALL", coverage="ALL", pair=p)
            partial = one(self.means, year="ALL", coverage="COMMON_PARTS", pair=p)
            projected = one(self.means, year="ALL", coverage="COMMON_G", pair=p)
            self.assertEqual((observed["n"], partial["n"], projected["n"]), (33, 21, 22))
            self.assertIsNone(observed["residual"])
            self.assertEqual(partial["residual"], 0)
            self.assertIsNone(projected["selection"])
            self.assertEqual(projected["residual"], 0)
        self.assertTrue(all(x["residual"] in (None, 0) for x in self.points))

    def test_log_bridge(self):
        with localcontext() as ctx:
            ctx.prec = 80
            for r in self.logs:
                direct = decimal(1+r["r1"]).ln() - decimal(1+r["r2"]).ln()
                self.assertLess(abs(direct-r["log_observed_diff"]), Decimal("1e-70"))
                self.assertTrue(r["factor_lower"] <= Q(r["factor"]) <= r["factor_upper"])
                if r["log_selection"] is not None:
                    value = r["log_exposure"]+r["log_selection"]-r["log_fee_diff"]+r["log_residual"]
                    self.assertLess(abs(direct-value), Decimal("1e-70"))
        bm = one(self.products, year="ALL", pair="B-M")
        self.assertGreater(bm["observed_diff"], 0)
        self.assertTrue(bm["product_ratio"] < 1 < bm["fee_restored_product"])
        self.assertEqual(sum(x["opposite"] for x in self.products), 1)
        for t in self.products:
            self.assertEqual(sign(t["product_ratio"]-1), sign(t["log_observed_diff"]))

    def test_replay_joint_date_cells(self):
        by_date = defaultdict(dict)
        for r in self.rows:
            by_date[key(r)][r["pair"]] = r["forms"]
        stored = defaultdict(set)
        for row in self.joint:
            k = key(row)
            z = assignment(row)
            values = [by_date[k][p][t].value(z) for p, t in axes(row)]
            self.assertTrue(all(x >= 0 for x in z.values()))
            self.assertEqual(values, [row["first"], row["second"], row["third"]])
            self.assertEqual("".join(symbol(sign(x)) for x in values), row["signs"])
            if row["pair"] == "ALL":
                stored[k, row["family"]].add(row["signs"])
        for k, triplet in by_date.items():
            for term in VARIABLE:
                forms = [triplet[p][term] for p in PAIRS]
                expected = {"".join(symbol(sign(f.value(z))) for f in forms) for z in cells(forms)}
                self.assertEqual(stored[k, term], expected)

    def test_incompatible_extremes(self):
        group = [r for r in self.rows if r["year"] == "2019" and r["period"] == 5]
        for z, expected in ((0, "-+-"), (1, "+++"), (2, "+-+")):
            got = [r["forms"]["projected_diff"].value({"2019.5.10": Q(z)}) for r in group]
            self.assertEqual("".join(symbol(sign(x)) for x in got), expected)
        self.assertTrue(all(-1 in signs(r["forms"]["projected_diff"]) for r in group))
        self.assertFalse(any(x["signs"] == "---" for x in self.joint
                             if x["year"] == "2019" and x["period"] == 5 and x["family"] == "projected_diff"))

    def test_joint_means_and_log_witnesses(self):
        for y in (*YEARS, "ALL"):
            rows = [r for r in self.cases if r["year"] == y and r["family"] == "projected_diff"]
            self.assertEqual(len({x["signs"] for x in rows}), 13)
            self.assertTrue(all(x["first"]+x["second"] == x["third"] for x in rows))
        self.assertFalse(any("?" in r["log_signs_at_z"] for r in self.cases))
        for r in self.cases:
            if r["family"] == "PARTS":
                self.assertFalse(r["log_signs_at_z"][0:2] == "++" and r["log_signs_at_z"][2] != "+")
        fixed = one(self.intervals, year="2020", pair="H-M")
        self.assertLess(fixed["selection_upper"], 0)
        self.assertLess(fixed["log_selection_upper"], 0)
        for r in self.intervals:
            if r["year"] == "ALL":
                for field in VARIABLE:
                    self.assertEqual((r[field+"_lower"], r[field+"_upper"]), ("-INF", "+INF"))

    def test_flip_ranges_and_witnesses(self):
        for r in self.flips:
            name = r["comparison"]
            self.assertIsInstance(name, str)
            a, b = COMPARISONS[str(name)]
            z = assignment(r)
            self.assertTrue(all(x >= 0 for x in z.values()))
            count = sum(x["forms"][a].value(z)*x["forms"][b].value(z) < 0
                        for x in self.rows if r["year"] in (x["year"], "ALL"))
            self.assertEqual(count, r["opposite"])
        for name, hi, lo in (("exposure_flip", 32, 9), ("selection_vs_observed", 35, 9),
                             ("projected_fee_flip", 16, 0), ("archive_fee_flip", 0, 0)):
            got = [r["opposite"] for r in self.flips if r["year"] == "ALL" and r["comparison"] == name]
            self.assertEqual(got, list(range(lo, hi+1)))
        self.assertEqual(sum(x["max_opposite"] for x in self.counts
                             if x["year"] == "ALL" and x["comparison"] == "exposure_flip"), 41)

    def test_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"trial"
            run(ROOT, out)
            self.assertEqual(len(list(out.iterdir())), 13)
            for name in ("attribution", "bounds", "logarithms"):
                content = (out/(name+".csv")).read_bytes()
                self.assertNotIn(b"\r", content)
                rows = list(csv.DictReader(content.decode().splitlines()))
                self.assertEqual(tuple(rows[0])[:6], (*KEY, "pair"))
                self.assertEqual(len(rows), 99)
                keys = [(r["year"], int(r["period"]), PAIRS.index(r["pair"])) for r in rows]
                self.assertEqual(keys, sorted(set(keys)))
                if name == "attribution":
                    self.assertEqual(tuple(rows[0])[6:12], FIELDS)
                    for x, y in zip(rows, self.points):
                        for f in FIELDS:
                            self.assertEqual(Q(x[f]) if x[f] else None, y[f])
                            self.assertEqual(x[f+"_status"] == "UNKNOWN", not bool(x[f]))
            self.assertEqual(len(read(out/"unknown.csv")), 42)
            self.assertEqual(json.loads((out/"summary.json").read_text())["limits"]["new_trading"], "STOP")
