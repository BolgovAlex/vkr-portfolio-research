"""Проверки на искусственных таблицах и точной сетке степеней"""

from copy import deepcopy
from decimal import Decimal as D, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
import importlib.util
from itertools import product
import json
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from run import evaluate, examples, request, USD
from report import figure, section
from sensitivity import boundary

W = (Q(1, 9), Q(4, 9), Q(4, 9))
K = USD*100_000


def geometric_distance(axis):
    """На линии ничьей минимум кусочно-линейного расстояния находится
    на грани симплекса либо в изломе pᵢ = wᵢ"""
    if sum(u*v for u, v in zip(axis, W)) == 0:
        return Q(0)
    candidates = []
    for i in range(3):
        j, k = (i+1) % 3, (i+2) % 3
        if axis[j] == axis[k]:
            continue
        for fixed in [Q(0), W[i]]:
            u = -(fixed*axis[i]+(1-fixed)*axis[k])/(axis[j]-axis[k])
            v = 1-fixed-u
            if min(u, v) >= 0:
                candidates.append((abs(fixed-W[i])+abs(u-W[j])+abs(v-W[k]))/2)
    return min(candidates, default=None)


def fixed(q):
    with localcontext() as context:
        context.prec, context.rounding = 120, ROUND_HALF_EVEN
        return format(D(q.numerator)/q.denominator, ".12f")


class Attribution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.all_results = evaluate(HERE.parents[4])

    def setUp(self):
        self.cases = examples()
        self.req = self.cases["chapter"]
        self.pairs = process(self.req)["pairs"]

    def test_import_purity_and_json(self):
        spec = importlib.util.spec_from_file_location("astra_isolated", HERE/"adapter.py")
        if not spec or not spec.loader:
            self.fail("импорт")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for q in self.cases.values():
            before = deepcopy(q)
            a = mod.process(q)
            self.assertEqual(q, before)
            self.assertEqual(a["status"], "OK")
            self.assertEqual(set(a["pairs"]), {"B-M", "B-H", "H-M"})
            self.assertEqual(json.loads(json.dumps(a, allow_nan=False)), process(before))

    def test_bad_types(self):
        for v in [True, False, -1, 1.0, "0", [], {}]:
            q = deepcopy(self.req)
            q["terminal_micro"]["B"][2] = v
            a = process(q)
            self.assertEqual(a["status"], "STOP")
            self.assertIn("B[2]", a["reason"])

    def test_shape(self):
        self.assertEqual(process(dict(op="log_attribution"))["status"], "UNKNOWN")
        full = self.req["terminal_micro"]
        for v in [None, [], {}, {"B": []}, dict(full, F=[]), dict(full, M=[K]*4),
                  dict(full, H=(K, K, K)), dict(full, B=None), dict(full, M=[K])]:
            self.assertEqual(process(dict(self.req, terminal_micro=v))["status"], "STOP")
        for q in [None, [], dict(self.req, op="annual_risk"), {}]:
            self.assertEqual(process(q)["status"], "STOP")

    def test_reconciliation_r75(self):
        summary = self.all_results["summary"]
        self.assertEqual(summary["r75_comparisons"], 30)
        self.assertEqual(summary["full_log_checks"], 22)
        self.assertEqual(summary["full_money_checks"], 24)
        self.assertEqual(summary["log_identities"], 24)
        self.assertEqual(self.pairs["B-M"]["expected_diff_micro"], "-46625000000/9")
        self.assertEqual(self.pairs["B-M"]["expected_log_diff_bp"], "1239.686396")

    def test_log_direct_sum_and_contributions(self):
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 125, ROUND_HALF_EVEN
            for q in self.cases.values():
                for key, pair in process(q)["pairs"].items():
                    x, y = [q["terminal_micro"][name] for name in key.split("-")]
                    logs = [None if not a or not b else (D(a).ln()-D(b).ln())*10_000
                            for a, b in zip(x, y)]
                    contributions = [None if v is None else v*n/9 for v, n in zip(logs, (1, 4, 4))]
                    for field, column in [("log_bp", logs), ("contribution_bp", contributions)]:
                        self.assertEqual(pair[field], [None if t is None else f"{t:.6f}" for t in column])
                    if None not in contributions:
                        total = sum(v for v in contributions if v is not None)
                        self.assertEqual(D(pair["expected_log_diff_bp"]), D(f"{total:.6f}"))
                    else:
                        self.assertIsNone(pair["expected_log_diff_bp"])

    def test_rounding_at_end_only(self):
        q = self.cases["ordinary"]
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 5, ROUND_DOWN
            pairs = process(q)["pairs"]
            self.assertEqual((ctx.prec, ctx.rounding), (5, ROUND_DOWN))
        self.assertEqual(pairs, process(q)["pairs"])
        self.assertTrue(any(sum(map(D, p["contribution_bp"])) != D(p["expected_log_diff_bp"])
                            for p in list(pairs.values())+list(self.pairs.values())))
        # У режимов 0 и 1 логарифмы противоположны, режим 2 дает ноль
        # При изменении веса 0 остальные делят остаток поровну
        self.assertEqual(process(self.cases["rounding"])["pairs"]["B-M"]["critical_mass"][0],
                         "0.333333333333")

    def test_zero_not_missing(self):
        pairs = process(self.cases["zero"])["pairs"]
        for key in ["B-M", "B-H"]:
            p = pairs[key]
            self.assertEqual(p["missing_mass"], "0")
            self.assertIsNotNone(p["expected_diff_micro"])
            self.assertIsNone(p["expected_log_diff_bp"])
            self.assertIsNone(p["log_bp"][0])
            self.assertIsNotNone(p["log_bp"][1])
            self.assertEqual(p["critical_mass"], [None]*3)
        self.assertIsNotNone(pairs["H-M"]["expected_log_diff_bp"])
        a = process(request([0]*3, [0]*3, [0]*3))["pairs"]["B-M"]
        self.assertEqual(a["expected_diff_micro"], "0")
        self.assertEqual(a["log_bp"], [None]*3)

    def test_missing_union_and_unaffected_pair(self):
        p = process(self.cases["missing"])["pairs"]["B-M"]
        self.assertEqual(p["missing_mass"], "5/9")
        self.assertEqual(p["diff_micro"], [None, None, 0])
        self.assertEqual(p["contribution_bp"], [None, None, "0.000000"])
        self.assertIsNone(p["expected_diff_micro"])
        self.assertIsNone(p["expected_log_diff_bp"])
        self.assertEqual(p["critical_mass"], [None]*3)
        q = deepcopy(self.req)
        q["terminal_micro"]["H"] = [None]*3
        a = process(q)["pairs"]
        self.assertEqual(a["B-M"], self.pairs["B-M"])
        self.assertEqual(a["B-H"]["missing_mass"], "1")

    def test_endpoint_and_flat(self):
        p = process(self.cases["endpoint"])["pairs"]["B-H"]
        self.assertEqual(p["critical_mass"], [None]*3)
        b = self.all_results["transfers"]["endpoint"]["B-H"]
        self.assertEqual(b["exact"], "5/9")
        self.assertFalse(b["can_reverse"])
        p = process(self.cases["tie"])["pairs"]
        self.assertEqual(p["H-M"]["critical_mass"], [None]*3)
        self.assertEqual(p["B-M"]["critical_mass"], ["0.111111111111", "0.444444444444", None])
        self.assertEqual(p["B-M"]["expected_log_diff_bp"], "0.000000")

    def test_tiny_strict_crossing(self):
        base = 10**160
        a = process(request([base+1, base-1, base], [base]*3, [base]*3))["pairs"]["B-M"]
        self.assertEqual(a["critical_mass"], ["0.333333333333", "0.166666666667", None])

    def test_ordinary_thresholds_without_power_base(self):
        q = self.cases["ordinary"]
        with localcontext() as ctx:
            ctx.prec = 130
            for key, pair in process(q)["pairs"].items():
                x, y = [q["terminal_micro"][name] for name in key.split("-")]
                d = [(D(a)/b).ln() for a, b in zip(x, y)]
                for j, t in enumerate(pair["critical_mass"]):
                    if t is not None:
                        other = (sum(v*n for v, n in zip(d, (1, 4, 4))) - d[j]*(1, 4, 4)[j])
                        residual = d[j]*D(t)+(1-D(t))*other/(8, 5, 5)[j]
                        self.assertLess(abs(residual), D("1e-12"))

    def test_exact_grid_and_distance(self):
        for axis in product(range(-2, 3), repeat=3):
            values = [int(K*Q(5, 4)**e) for e in axis]
            pair = process(request(values, [K]*3, [K]*3))["pairs"]["B-M"]
            result = boundary(values, [K]*3)
            expected = geometric_distance(axis)
            if expected is None:
                self.assertEqual(result["status"], "IMPOSSIBLE")
            else:
                self.assertEqual(result["distance"], fixed(expected))
                self.assertEqual(Q(result["exact"]), expected)
                weights = tuple(map(Q, result["weights"]))
                self.assertEqual(sum(p*v for p, v in zip(weights, axis)), 0)
            for i, t in enumerate(pair["critical_mass"]):
                j, k = (i+1) % 3, (i+2) % 3
                other = (axis[j]*W[j]+axis[k]*W[k])/(W[j]+W[k])
                if axis[i]*other < 0:
                    self.assertEqual(t, fixed(other/(other-axis[i])))
                else:
                    self.assertIsNone(t)

    def test_two_donors(self):
        r = self.all_results["transfers"]["two_donors"]["B-M"]
        self.assertEqual(r["exact"], "2/9")
        self.assertEqual(r["moves"], [dict(source=0, target=2, mass="1/9")])
        self.assertEqual(r["weights"], ["0", "1/3", "2/3"])

    def test_unknown_undefined_and_tie(self):
        for name, state in [("zero", "UNDEFINED"), ("missing", "UNKNOWN"),
                            ("strict", "IMPOSSIBLE"), ("tie", "TIE")]:
            r = self.all_results["transfers"][name]["B-M"]
            self.assertEqual(r["status"], state)
            self.assertEqual(r["distance"], "0.000000000000" if name == "tie" else None)

    def test_simplex(self):
        area = self.all_results["simplex"]
        self.assertEqual(area["minimum"]["any_pair"]["mass"], "1/72")
        self.assertEqual(area["minimum"]["B_lead"]["mass"], "1/9")
        self.assertEqual({tuple(row) for row in area["closure"]},
                         {("0", "0", "1"), ("0", "2/3", "1/3"),
                          ("1/3", "2/3", "0"), ("2/5", "3/5", "0")})
        probes = area["probes"]
        self.assertTrue(probes["reference"]["leader"])
        self.assertTrue(all(probes["inside_slices_only"]["one_at_a_time"].values()))
        self.assertFalse(probes["inside_slices_only"]["leader"])
        self.assertFalse(all(probes["inside_region_only"]["one_at_a_time"].values()))
        self.assertTrue(probes["inside_region_only"]["leader"])

    def test_report_and_figure(self):
        text = section(self.all_results)
        for value in ("5 180,56", "1 239,69", "1/72", "1/9", "figure.svg"):
            self.assertIn(value, text)
        svg = ElementTree.fromstring(figure(self.all_results))
        self.assertEqual(len(svg.findall(".//{*}polyline")), 2)
        self.assertIn("Исходные веса", " ".join(svg.itertext()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
