"""Проверки денежного разложения и непрерывного предела при равенстве"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from itertools import permutations
from math import factorial, prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r211 import feed
from r211.results.astra.api import attribution, study, _criterion


def small_case() -> dict:
    rows = []
    left = right = feed.START
    for i, (x, z) in enumerate(((D("1.1"), D(1)), (D("1.2"), D("1.2")),
                                (D("0.9"), D("1.05")))):
        total = (x.ln() - z.ln()) * 10_000
        rows.append(dict(
            year=2000 + i,
            left=dict(open=left, close=left * x),
            right=dict(open=right, close=right * z),
            log_bp=dict(fee=-20, equity_share=200, selection=total - 180,
                        q_first=300, r_second=total - 280, q_second=100, r_first=total - 80),
        ))
        left *= x
        right *= z
    return dict(years=rows, left=dict(nav_usd=left), right=dict(nav_usd=right))


def enumerate_weights(rows):
    pairs = [feed.factors(row) for row in rows]
    n = len(rows)
    weights = [D(0)] * n
    for order in permutations(range(n)):
        state = [z for x, z in pairs]
        for i in order:
            x, z = pairs[i]
            before = feed.START * prod(state)
            state[i] = x
            after = feed.START * prod(state)
            weights[i] += before if x == z else (after - before) / (x.ln() - z.ln())
    return [w / factorial(n) for w in weights]


class Identity(unittest.TestCase):
    def test_orders_and_equal_factors(self):
        with localcontext() as ctx:
            ctx.prec = 55
            c = small_case()
            result = attribution(c)
            expected = enumerate_weights(c["years"])
            for i, y in enumerate(result["years"]):
                self.assertLess(abs(D(y["weight_usd"]) - expected[i]), D("1e-40"))
                for k, part in feed.components(c["years"][i]).items():
                    self.assertLess(abs(D(y[k]) - expected[i] * part), D("1e-40"))
            equal = result["years"][1]
            self.assertEqual(D(equal["weight_usd"]), 122_700)
            self.assertEqual([D(equal[k]) for k in ("fee", "q", "r", "total")],
                             [D("-245.4"), D(2454), D("-2208.6"), D(0)])

    def test_reverse_books(self):
        c = feed.cases()[0]
        reversed_case = deepcopy(c)
        for row in [reversed_case, *reversed_case["years"]]:
            row["left"], row["right"] = row["right"], row["left"]
            bp = row["log_bp"]
            mirror = dict(q_first="q_second", q_second="q_first",
                          r_first="r_second", r_second="r_first")
            row["log_bp"] = {k: -D(bp[mirror.get(k, k)]) for k in bp}
        a, b = attribution(c), attribution(reversed_case)
        self.assertEqual(D(a["delta_usd"]), -D(b["delta_usd"]))
        for mode, reverse in (("mean", "mean"), ("qr", "rq"), ("rq", "qr")):
            for k in feed.KEYS:
                self.assertLess(abs(D(a["modes"][mode][k]) + D(b["modes"][reverse][k])),
                                D("1e-15"))

    def test_cent_and_bad_residual(self):
        self.assertEqual(_criterion(D(-10), D("-10.01"))["status"], "UNKNOWN")
        self.assertEqual(_criterion(D(-10), D("-10.010001"))["status"], "PASS")
        c = small_case()
        c["years"][1]["log_bp"]["fee"] = -19
        with self.assertRaisesRegex(ValueError, "STOP"):
            attribution(c)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_main(self):
        primary = self.result["cases"]["STRICT/B-H"]
        self.assertEqual(D(primary["delta_usd"]), D("-88503.81401590697"))
        self.assertEqual(D(primary["modes"]["mean"]["r"]).quantize(feed.CENT),
                         D("-118474.34"))
        main = self.result["summary"]["STRICT/B-H"]
        self.assertEqual(D(main["checks"]["mean"]["compensation_usd"]).quantize(feed.CENT),
                         D("29970.53"))
        self.assertEqual(main["largest_abs_r"], [1998, 1999, 2011])
        self.assertTrue(all(v["status"] == "PASS" for v in main["checks"].values()))

    def test_six_cases_and_panel(self):
        cases = self.result["cases"]
        self.assertEqual(len(cases), 6)
        for key, c in cases.items():
            years = c["years"]
            self.assertEqual(len(years), 23 if key.startswith("STRICT/") else 25)
            for mode in c["modes"].values():
                self.assertLess(abs(sum(map(D, mode.values())) - D(c["delta_usd"])), D("1e-8"))
            for k in feed.KEYS:
                self.assertLess(abs(sum(D(y[k]) for y in years) - D(c["modes"]["mean"][k])),
                                D("1e-15"))
        p = self.result["panel"]
        self.assertEqual(set(p), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual((len(p["rows"]), len(p["columns"])), (6, 6))
        for row in [p["columns"], *p["rows"]]:
            self.assertEqual(len(row), 6)
            self.assertTrue(all(isinstance(x, str) and x for x in row))
        self.assertEqual(p["rows"][0][2], "-118 474,34")
