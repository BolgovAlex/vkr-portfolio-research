"""Проверки R80, включая независимое интегрирование эмпирической функции распределения"""

from collections import Counter, defaultdict
from fractions import Fraction as Q
import hashlib
from pathlib import Path
import struct
import sys
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run
import report
from score import Empirical, Pair, basket, basket_floor, complete


def cdf_score(ensemble, y):
    """Интеграл квадрата разности ступенчатой функции и индикатора исхода"""
    freq = Counter(ensemble)
    grid = sorted(set(freq) | {y})
    total, n, mass = Q(0), len(ensemble), 0
    for a, b in zip(grid, grid[1:]):
        mass += freq[a]
        total += (b-a)*(mass-n*int(a >= y))**2
    return total*10000/(n*n)


def contrast(h, b, y):
    return cdf_score(b, y)-cdf_score(h, y)


class Formula(unittest.TestCase):
    def test_denominator_includes_diagonal(self):
        r = Empirical([Q(0), Q(1)]).evaluate(Q(1, 2))
        self.assertEqual((r.distance, r.dispersion, r.crps), (5000, 2500, 2500))

    def test_coincident_nodes_and_ties(self):
        x = [Q(0), Q(-1), Q(0), Q(1, 10)]*15
        pair = Pair(x, x[::-1])
        low, high, points = pair.envelope(Q(-1))
        self.assertEqual(len(points), 3)
        self.assertEqual(low, high)
        self.assertEqual(low, (Q(-1), 0))
        for y in (Q(-1), Q(-1, 3), Q(0), Q(1, 10), Q(9)):
            self.assertEqual(pair.h.evaluate(y).crps, cdf_score(x, y))

    def test_constant_tail_and_left_above_all_nodes(self):
        pair = Pair([Q(0)]*60, [Q(1, 3)]*60)
        low, high, points = pair.envelope(Q(1, 2))
        self.assertEqual(len(points), 1)
        self.assertEqual(low, high)
        self.assertEqual(low[1], -Q(10000, 3))
        self.assertEqual(pair.evaluate(Q(10**150))[2].crps, low[1])
        self.assertEqual(pair.envelope(Q(0))[1], (Q(0), Q(10000, 3)))

    def test_linear_segments(self):
        h = [Q(-1, 2), Q(0), Q(0), Q(1, 2)]*15
        b = [Q(-1, 4), Q(1, 2), Q(3, 5)]*20
        low, high, grid = Pair(h, b).envelope(Q(-3, 8))
        self.assertEqual(grid[0][0], Q(-3, 8))
        for (u, a), (v, z) in zip(grid, grid[1:]):
            middle = contrast(h, b, (u+v)/2)
            self.assertEqual(middle, (a+z)/2)
            self.assertTrue(low[1] <= middle <= high[1])

    def test_joint_rows_before_sorting(self):
        h = [(Q(1), Q(-1), *([Q(0)]*14)), (Q(-1), Q(1), *([Q(0)]*14))]
        b = [(Q(1), Q(1), *([Q(0)]*14)), (Q(-1), Q(-1), *([Q(0)]*14))]
        self.assertTrue(all(contrast(x, z, Q(0)) == 0 for x, z in zip(zip(*h), zip(*b))))
        self.assertEqual(Pair(map(basket, h), map(basket, b)).evaluate(Q(0))[2].crps, 500)

    def test_partial_basket_and_witness(self):
        values = [Q(1, 7)]*14+[None, None]
        left = basket_floor(values)
        self.assertEqual(left, 0)
        for target in (left, Q(1, 300), Q(100)):
            filled = complete(values, target)
            self.assertEqual(filled[:14], values[:14])
            self.assertEqual(min(filled), -1)
            self.assertEqual(basket(filled), target)
        self.assertEqual(basket_floor([None]*16), -Q(4, 5))
        with self.assertRaisesRegex(ValueError, "STOP"):
            complete(values, left-Q(1, 100000))
        with self.assertRaisesRegex(ValueError, "STOP"):
            basket_floor([Q(0)]*16)

    def test_exact_sign_and_tied_influence(self):
        eps = Q(1, 2**80)
        y = Q(1, 2)+eps
        self.assertEqual(float(y), 0.5)
        self.assertEqual(run.scores(Pair([Q(0)], [Q(1)]), y)["sign"], -1)
        self.assertEqual(run.bounds(-eps, Q(0))["strict_order"], "UNKNOWN")
        self.assertEqual(run.bounds(-2*eps, -eps)["strict_order"], "B_LOWER")
        result = dict(deletions=[], influence=[])
        run.leave_out([dict(signal=t, delta_bp=Q(3)) for t in ("b", "a", "c")],
                      "test", "issues", "date", result)
        self.assertEqual(result["influence"][0]["omitted"], "a")

    def test_bad_matrix(self):
        key = ("2020", "test", "history", "separate")
        rows = [[*key[1:], str(i)]+["0"]*16 for i in range(1, 61)]
        sha = hashlib.sha256(struct.pack("<960d", *([0]*960))).hexdigest()
        self.assertEqual(run.parse_matrix(rows, key, sha)[0][0], 0)
        for x in ("-1.1", "nan", "inf", "", "0.001"):
            rows[1][4] = x
            with self.assertRaisesRegex(ValueError, "STOP"):
                run.parse_matrix(rows, key, sha)
        rows[1] = rows[0]
        with self.assertRaisesRegex(ValueError, "STOP"):
            run.parse_matrix(rows, key, sha)


class Outcomes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = run.load(HERE.parents[4])
        cls.out = run.analyze(cls.cases)
        cls.summary = cls.out["summary"]

    def test_coverage(self):
        self.assertEqual(len(self.cases), 36)
        self.assertEqual(self.summary["issues_by_status"], dict(CONDITIONAL=514, UNKNOWN=14, NO_HORIZON=48))
        self.assertEqual(self.summary["baskets_by_status"], dict(CONDITIONAL=21, UNKNOWN=12, NO_HORIZON=3))
        self.assertEqual(self.summary["conditional_crps_values"], 1070)
        self.assertEqual(len(self.out["available"]), 33)
        self.assertEqual(len(self.out["common"]), 42)
        self.assertEqual(len(self.out["deletions"]), 90)
        self.assertEqual(len(self.out["witnesses"]), 56)
        self.assertEqual(self.summary["trading"], "STOP")

    def test_missing_is_not_zero(self):
        for family in ("issues", "baskets"):
            for r in self.out[family]:
                if r["status"] != "CONDITIONAL":
                    self.assertFalse(r["outcome"])
                    self.assertIsNone(r["delta_bp"])
                    self.assertIsNone(r["sign"])
                    self.assertIsNotNone(r["H_dispersion_bp"])
        first = next(r for r in self.out["issues"] if r["status"] == "UNKNOWN")
        group = self.cases[first["year"], first["signal"]][2]
        row = group[first["ordinal"]-1].copy()
        row[12] = "0"
        with self.assertRaisesRegex(ValueError, "STOP"):
            run.validate_outcome(row, row[:4], False)

    def test_all_known_against_independent_integral(self):
        for i, (key, (names, forecasts, group, outcomes)) in enumerate(self.cases.items()):
            for method, code in zip(run.METHODS, ("H", "B")):
                x = forecasts[method]
                for j, y in enumerate(outcomes):
                    r = self.out["issues"][i*16+j]
                    self.assertEqual((r["year"], r["signal"], r["security_id"]), (*key, names[j]))
                    if y is not None:
                        self.assertEqual(r[code+"_crps_bp"], cdf_score([v[j] for v in x], y))
                if None not in outcomes:
                    expected = cdf_score([sum(v)/20 for v in x], sum(outcomes)/20)
                    self.assertEqual(self.out["baskets"][i][code+"_crps_bp"], expected)

    def test_same_sample_and_components(self):
        h, b = [run.select(self.out["common"], "ALL", m) for m in run.METRICS]
        self.assertEqual([r["signal"] for r in h], [r["signal"] for r in b])
        self.assertEqual(Counter(r["year"] for r in h), {"2019": 5, "2020": 9, "2021": 7})
        for row in h:
            keys = [r for r in self.out["issues"] if r["signal"] == row["signal"]]
            self.assertEqual(len(keys), 16)
            self.assertEqual(sum(r["delta_bp"] for r in keys)/16, row["delta_bp"])
        for r in self.out["common"]+self.out["groups"]:
            self.assertEqual(r["delta_bp"], r["B_crps_bp"]-r["H_crps_bp"])
            self.assertEqual(r["delta_bp"], r["delta_distance_bp"]-r["delta_dispersion_bp"])
        self.assertEqual(len(self.summary["opposite_signs"]), 5)

    def test_all_deletions(self):
        for row in self.out["deletions"]:
            full = run.select(self.out["common"], row["period"], row["metric"])
            field = "year" if row["unit"] == "start" else "signal"
            removed = [r["delta_bp"] for r in full if r[field] == row["omitted"]]
            shift = (len(removed)*row["initial_bp"]-sum(removed))/row["retained"]
            self.assertEqual(shift, row["shift_bp"])
            self.assertEqual(row["initial_bp"]+shift, row["remaining_bp"])
            self.assertEqual(row["changed"], int(row["period"] == "2020" and row["omitted"] == "2020-03-31"))
        for r in self.out["influence"]:
            matches = [z for z in self.out["deletions"] if all(z[f] == r[f] for f in ("period", "metric", "unit"))]
            self.assertEqual(r["omitted"], min(matches, key=lambda a: (-abs(a["shift_bp"]), a["omitted"]))["omitted"])

    def test_feasible_nodes_and_exact_envelopes(self):
        grouped = defaultdict(list)
        for r in self.out["nodes"]:
            grouped[r["year"], r["signal"], r["ordinal"]].append(r)
        self.assertEqual(len(grouped), 26)
        for (year, t, j), points in grouped.items():
            _, forecast, _, outcomes = self.cases[year, t]
            if j:
                self.assertIsNone(outcomes[j-1])
                left = Q(-1)
                h, b = ([row[j-1] for row in forecast[m]] for m in run.METHODS)
            else:
                left = (sum(x for x in outcomes if x is not None)-outcomes.count(None))/20
                h, b = ([sum(row)/20 for row in forecast[m]] for m in run.METHODS)
            grid = sorted({x for x in h+b+[left] if x >= left})
            self.assertEqual(grid, [Q(r["y_exact"]) for r in points])
            self.assertEqual(contrast(h, b, grid[-1]+1000), points[-1]["delta_bp"])
            for p in (min(points, key=lambda r: r["delta_bp"]), max(points, key=lambda r: r["delta_bp"])):
                self.assertEqual(contrast(h, b, Q(p["y_exact"])), p["delta_bp"])
                self.assertTrue(p["min_witness"] or p["max_witness"])

    def test_joint_witnesses_on_same_values(self):
        for witness in self.summary["joint_examples"]:
            name = witness["witness"]
            metric, side = name.split("_")
            recorded = {(r["year"], r["signal"], r["ordinal"]): Q(r["assumed_y"])
                        for r in self.out["witnesses"] if r["metric"] == metric and r["side"] == side}
            self.assertEqual(len(recorded), 14)
            issue_d, basket_d = [], []
            for key, (_, forecasts, rows, outcomes) in self.cases.items():
                if rows[0][13] == "NO_HORIZON":
                    continue
                h, b = [forecasts[m] for m in run.METHODS]
                values = [recorded[*key, j] if v is None else v for j, v in enumerate(outcomes, 1)]
                self.assertGreaterEqual(min(values), -1)
                issue_d.append(sum(contrast(x, z, y) for x, z, y in zip(zip(*h), zip(*b), values))/16)
                basket_d.append(contrast([sum(v)/20 for v in h], [sum(v)/20 for v in b], sum(values)/20))
            self.assertEqual(len(issue_d), 33)
            self.assertEqual(sum(issue_d)/33, witness["issues_bp"])
            self.assertEqual(sum(basket_d)/33, witness["basket_bp"])
            bound = next(r for r in self.out["bounds"] if r["period"] == "ALL" and r["metric"] == metric)
            self.assertEqual(witness[metric+"_bp"], bound[side+"_bp"])

    def test_exact_bounds_and_signs(self):
        incomplete = [r for r in self.out["dates"] if r["metric"] == "basket" and r["missing"]]
        self.assertEqual(len(incomplete), 12)
        self.assertTrue(all(r["lower_bp"] < 0 < r["upper_bp"] for r in incomplete))
        for r in self.out["bounds"]:
            values = run.select(self.out["dates"], r["period"], r["metric"])
            self.assertEqual(len(values), 33 if r["period"] == "ALL" else 11)
            for edge in ("lower", "upper"):
                self.assertEqual(Q(r[edge+"_exact"]), sum(x[edge+"_bp"] for x in values)/len(values))
            if r["metric"] == "issues" or r["period"] == "2020":
                self.assertLess(r["upper_bp"], 0)
                self.assertEqual(r["strict_order"], "B_LOWER")
            else:
                self.assertTrue(r["lower_bp"] < 0 < r["upper_bp"])
                self.assertEqual(r["strict_order"], "UNKNOWN")
        self.assertEqual(min(abs(r["upper_bp"]) for r in self.out["dates"] if r["metric"] == "issues"),
                         next(abs(r["upper_bp"]) for r in self.out["dates"]
                              if r["metric"] == "issues" and r["signal"] == "2020-05-29"))

    def test_report_and_figure(self):
        text = report.section(self.out)
        for token in ("30,34", "30,37", "−30,23", "−23,62", "−32,69", "20,80", "0,039", "figure.svg"):
            self.assertIn(token, text)
        svg = ElementTree.fromstring(report.figure(self.out))
        self.assertEqual(len(svg.findall(".//{*}circle")), 9)
        for row in self.out["bounds"]:
            self.assertIn(report.interval(row), list(svg.itertext()))


if __name__ == "__main__":
    unittest.main()
