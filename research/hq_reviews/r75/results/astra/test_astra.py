"""Точечные и исчерпывающие авторские тесты на вымышленных исходах"""

import copy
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
from analysis_m04 import K, USD, check_r74, examples, joint, regimes, request, signs
from report import figure, sign_counts
from run import reference, rejected


def log_oracle(left, right):
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 120, ROUND_HALF_EVEN
        ratios = [D(x)/D(y) for x, y in zip(left, right)]
        avg = sum(ratios[i].ln() for i in [0]+[1]*4+[2]*4)/9
        return format(10_000*avg, ".6f")


class Contract(unittest.TestCase):
    def setUp(self):
        self.cases = examples()

    def test_isolated_import_and_stable_json(self):
        spec = importlib.util.spec_from_file_location("isolated", HERE/"adapter.py")
        if not spec or not spec.loader:
            self.fail("импорт")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for q in self.cases.values():
            before = copy.deepcopy(q)
            a = mod.process(q)
            self.assertEqual(q, before)
            self.assertEqual(a["status"], "OK")
            self.assertEqual(set(a["books"]), set("HBM"))
            self.assertEqual(set(a["pairs"]), {"B-M", "H-M", "B-H"})
            self.assertEqual(json.loads(json.dumps(a, allow_nan=False)), process(before))

    def test_shape_and_types(self):
        req = self.cases["opposite"]
        for invalid in [True, False, -1, 0.0, "0", [], {}]:
            q = copy.deepcopy(req)
            q["terminal_micro"]["M"][1] = invalid
            ans = process(q)
            self.assertEqual(ans["status"], "STOP")
            self.assertIn("M[1]", ans["reason"])
        full = req["terminal_micro"]
        for invalid in [None, [], {}, {"H": []}, dict(full, A=[]), dict(full, B=[K, K]),
                        dict(full, H=(K, K, K)), dict(full, M=None), dict(full, M=[K]*4)]:
            self.assertEqual(process(dict(req, terminal_micro=invalid))["status"], "STOP")
        for q in (None, {}, [], dict(req, op="loss_limit")):
            self.assertEqual(process(q)["status"], "STOP")

    def test_stop_before_metrics(self):
        for flag in [False, 1, 0, "true", None, [], {}]:
            for case in ["all_unknown", "majority"]:
                ans = process(dict(self.cases[case], valid_common=flag))
                self.assertEqual(set(ans), {"status", "reason"})
                self.assertEqual(ans["status"], "STOP")
                self.assertIn("valid_common", ans["reason"])
        self.assertEqual(process({"op": "annual_risk"})["status"], "UNKNOWN")
        self.assertEqual(rejected()["no_observations"]["response"]["status"], "UNKNOWN")

    def test_r74_for_all_single_books(self):
        old = reference(HERE.parents[4])
        for vector in product([None, 0, 1, 75_000*USD-1, 75_000*USD,
                               90_000*USD, K, K+1], repeat=3):
            q = request(vector, vector[::-1], vector[1:]+vector[:1])
            check_r74(old, q, process(q))

    def test_strict_thresholds(self):
        books = process(self.cases["thresholds"])["books"]
        self.assertEqual(books["H"]["p10"], ["4/9"]*2)
        self.assertEqual(books["H"]["p25"], ["0"]*2)
        self.assertEqual(books["H"]["verdict"], "PASS")
        self.assertEqual(books["B"]["p10"], ["1/9"]*2)
        self.assertEqual(books["B"]["p25"], ["0"]*2)
        self.assertEqual(books["M"]["p25"], ["1/9", "5/9"])
        self.assertEqual(books["M"]["verdict"], "FAIL")
        for key in ["var95_micro", "es95_micro", "expected_gain_micro", "expected_log_bp"]:
            self.assertIsNone(books["M"][key])

    def test_equal_books_and_negative_worst_loss(self):
        a = process(self.cases["constant"])
        self.assertEqual(a["books"]["B"]["var95_micro"], -10_000*USD)
        self.assertEqual(a["books"]["B"]["es95_micro"], -10_000*USD)
        self.assertEqual(a["pairs"]["B-H"]["paired_var_micro"], -10_000*USD)
        self.assertEqual(a["pairs"]["H-M"], dict(missing_mass="0", expected_log_diff_bp="0.000000",
                         var_diff_micro=0, paired_var_micro=0, p_x_lower=["0", "0"]))

    def test_logarithms_without_rounding_intermediate_values(self):
        data = [[K, K*3, K//2], [K-17, K*2, K+2], [K*7, 1, K*5]]
        q = request(*data)
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 5, ROUND_DOWN
            a = process(q)
            self.assertEqual((ctx.prec, ctx.rounding), (5, ROUND_DOWN))
        for name, book in a["books"].items():
            values = q["terminal_micro"][name]
            self.assertEqual(book["expected_log_bp"], log_oracle(values, [K]*3))
            self.assertEqual(Q(book["expected_gain_micro"]), Q(values[0]+4*sum(values[1:]), 9)-K)
        for key, pair in a["pairs"].items():
            x, y = key.split("-")
            self.assertEqual(pair["expected_log_diff_bp"],
                             log_oracle(q["terminal_micro"][x], q["terminal_micro"][y]))

    def test_common_scale_and_zero_log_by_product(self):
        a = process(request([K]*3, [K*16, K//2, K], [K]*3))
        self.assertEqual(a["pairs"]["B-M"]["expected_log_diff_bp"], "0.000000")
        self.assertEqual(a["books"]["B"]["expected_log_bp"], "0.000000")
        self.assertEqual(a["pairs"]["B-M"]["p_x_lower"], ["4/9"]*2)

    def test_zero_and_incomplete(self):
        a = process(self.cases["zero"])
        self.assertEqual(a["books"]["B"]["expected_log_bp"], "-Infinity")
        self.assertEqual(a["books"]["B"]["es95_micro"], K)
        self.assertIsNone(a["pairs"]["B-M"]["expected_log_diff_bp"])
        self.assertEqual(a["pairs"]["B-M"]["paired_var_micro"], K)
        b = process(self.cases["missing"])
        self.assertEqual(b["pairs"]["B-M"]["missing_mass"], "1")
        self.assertEqual(b["pairs"]["B-M"]["p_x_lower"], ["0", "8/9"])
        self.assertIsNone(b["books"]["B"]["expected_log_bp"])
        self.assertEqual(b["books"]["B"]["verdict"], "FAIL")
        self.assertEqual(b["books"]["M"]["p25"], ["1/9", "1"])
        self.assertEqual(b["books"]["H"]["expected_log_bp"], "-Infinity")

    def test_no_renormalization_or_double_counting(self):
        q = request([K]*3, [K, None, 1], [K, None, K])
        a = process(q)
        self.assertEqual(a["books"]["M"]["verdict"], "UNKNOWN")
        self.assertEqual(a["books"]["H"]["verdict"], "PASS")
        self.assertEqual(a["pairs"]["B-M"]["p_x_lower"], ["4/9", "8/9"])
        self.assertEqual(a["pairs"]["B-M"]["missing_mass"], "4/9")
        for k in ("paired_var_micro", "var_diff_micro", "expected_log_diff_bp"):
            self.assertIsNone(a["pairs"]["B-M"][k])
        b = process(self.cases["joint"])
        self.assertEqual(b["pairs"]["B-M"]["var_diff_micro"], 1)
        self.assertIsNone(b["pairs"]["B-H"]["var_diff_micro"])

    def test_unknown_all(self):
        a = process(self.cases["all_unknown"])
        self.assertEqual(a["status"], "OK")
        for book in a["books"].values():
            self.assertEqual(book["missing_mass"], "1")
            self.assertEqual(book["p10"], ["0", "1"])
            self.assertEqual(book["verdict"], "UNKNOWN")
        for pair in a["pairs"].values():
            self.assertEqual(pair["p_x_lower"], ["0", "1"])

    def test_opposite_and_extrema(self):
        for case, delta, paired in [("opposite", -10, 20), ("upper", 10, 10),
                                    ("lower", -10, 10), ("same_worst", -5, 30)]:
            p = process(self.cases[case])["pairs"]["B-M"]
            self.assertEqual(p["var_diff_micro"], delta*1000*USD)
            self.assertEqual(p["paired_var_micro"], paired*1000*USD)

    def test_sign_counts_include_zero(self):
        counts = sign_counts()
        self.assertEqual(counts, {(-1, -1): 27, (-1, 0): 78, (-1, 1): 54,
                                  (0, 0): 111, (0, 1): 300, (1, 1): 159})
        self.assertEqual(sum(n for (a, b), n in counts.items() if a != b), 432)

    def test_majority(self):
        a = process(self.cases["majority"])
        self.assertEqual(Q(a["books"]["B"]["expected_gain_micro"])/USD, Q(2000, 3))
        self.assertEqual(a["pairs"]["B-M"]["p_x_lower"], ["1/9"]*2)
        self.assertEqual(a["pairs"]["B-M"]["expected_log_diff_bp"], "-168.753325")

    def test_joint_adjacent_and_wider(self):
        def outcomes(case):
            return set(joint([signs(t) for t in regimes(self.cases[case])]))
        two = {(1, 1, 0), (1, 0, 1)}
        self.assertEqual(outcomes("joint"), two)
        self.assertEqual(outcomes("wider"), two | {(1, 1, 1)})

    def test_order_compression_against_full_enumeration(self):
        for t in product([None, 0, 1, 2, 4], repeat=3):
            opts = [range(7) if v is None else [v] for v in t]
            oracle = {(b < m, h < m, b < h) for h, b, m in product(*opts)}
            self.assertEqual(set(signs(t)), oracle)

    def test_joint_witnesses_fill_only_unknowns(self):
        for q in self.cases.values():
            original = regimes(q)
            for numerators, rows in joint([signs(t) for t in original]).items():
                for src, dst in zip(original, rows):
                    self.assertTrue(all(b >= 0 and a in (b, None) for a, b in zip(src, dst)))
                a = process(request(*zip(*rows)))
                for k, n in zip(("B-M", "H-M", "B-H"), numerators):
                    self.assertEqual(a["pairs"][k]["p_x_lower"], [str(Q(n, 9))]*2)

    def test_svg(self):
        data = {k: dict(request=q, response=process(q)) for k, q in self.cases.items()}
        image = ElementTree.fromstring(figure(data))
        text = " ".join(image.itertext())
        self.assertIn("20 − 30 = -10", text)
        self.assertIn("Максимум = +20", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
