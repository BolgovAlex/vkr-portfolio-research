"""Проверка точного порога с комиссией, включая совпадающие ступени"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r209 import feed
from r209.results.astra.api import frontier, study


def check_costs(c, bp=None, before=False, fractional=False):
    """Проверка через раздельные суммы книг и исходные лимиты"""
    costs = {c["left"]: 0, c["right"]: 0}
    steps = {}
    for key, g in c["groups"].items():
        if c["direction"] * (g["qty"].get(c["left"], 0) - g["qty"].get(c["right"], 0)) <= 0:
            continue
        p, d = g["p"], g["d"]
        t = min(d * (v - p) for v in g["limits"].values())
        if bp is not None:
            rate = Fraction(bp) * p / 10_000
            if not fractional:
                rate = (rate.numerator - int(before)) // rate.denominator
            t = min(t, rate)
        if t:
            steps[key] = t
        for book in costs:
            q = g["qty"].get(book, 0)
            old = q * p * (d * 10_000 + 3)
            new = q * (p + d * t) * (d * 10_000 + 3)
            costs[book] += new - old
    residue = c["delta"] - costs[c["left"]] + costs[c["right"]]
    return c["direction"] * residue, steps


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_primary(self):
        r = self.result["cases"]["B-H/ALL"]
        self.assertEqual(r["threshold_bp"], "160000/2603")
        self.assertEqual((r["margin_before"], r["margin_at"]), (143_436, -1_066_927))
        self.assertEqual(r["levels"]["10"], 3_250_570_425)
        self.assertEqual(r["steps"]["2020-09-01/CUSIP.194162103/BUY"], 48)
        summary = self.result["summary"]
        self.assertEqual(summary["B-H/ALL"]["discrete_margin_at_continuous"], 44_172_251)
        self.assertEqual({k for k, s in summary.items() if s["sign_at_10"] == "FAIL"},
                         {"B-H/PLAN_CLOSE_3", "B-M/PLAN_CLOSE_3"})

    def test_both_sides_of_each_threshold(self):
        for c in feed.cases():
            r = self.result["cases"][c["id"]]
            self.assertEqual(r["status"], "CROSS")
            b = Fraction(r["threshold_bp"])
            self.assertEqual(check_costs(c, b, before=True)[0], r["margin_before"])
            self.assertEqual(check_costs(c, b), (r["margin_at"], r["steps"]))
            self.assertGreater(r["margin_before"], 0)
            self.assertLessEqual(r["margin_at"], 0)
            self.assertEqual(check_costs(c)[0], r["margin_floor"])
            for bp in feed.LEVELS:
                self.assertEqual(check_costs(c, bp)[0], r["levels"][str(bp)])
            lower = Fraction(self.result["summary"][c["id"]]["continuous_bp"])
            self.assertLessEqual(lower, b)
            self.assertEqual(check_costs(c, lower, fractional=True)[0], 0)


def example(delta, groups):
    return dict(left="B", right="H", delta=delta,
                direction=(delta > 0) - (delta < 0), groups=groups)


class Edges(unittest.TestCase):
    def test_same_rate(self):
        # При 1 б.п. вместе приходят первый шаг покупки и второй шаг продажи
        c = example(20_000, {
            "buy": dict(d=1, p=10_000, qty={"B": 1}, limits={"B": 10_001}, cap=1),
            "sell": dict(d=-1, p=20_000, qty={"B": 1}, limits={"B": 19_998}, cap=2),
        })
        r = frontier(c)
        self.assertEqual((r["threshold_bp"], r["margin_before"], r["margin_at"]),
                         ("1", 10_003, -9_997))
        self.assertEqual(r["steps"], {"buy": 1, "sell": 2})

    def test_touch_and_third_limit(self):
        groups = {"sell": dict(d=-1, p=10_000, qty={"M": 3, "H": 2, "B": 1},
                               limits={"M": 9_999, "H": 9_998, "B": 9_998}, cap=1)}
        exact = frontier(example(-9_997, groups))
        self.assertEqual((exact["status"], exact["margin_at"]), ("CROSS", 0))
        short = frontier(example(-9_998, groups))
        self.assertEqual((short["status"], short["margin_floor"]), ("NO_CROSS", 1))
        self.assertEqual(short["steps"], {"sell": 1})
        for key in ("threshold_bp", "margin_before", "margin_at"):
            self.assertIsNone(short[key])
        self.assertEqual(frontier(example(0, groups))["status"], "UNKNOWN")
        groups["sell"]["cap"] = 2
        with self.assertRaises(ValueError):
            frontier(example(-9_998, groups))

    def test_missing_price(self):
        result = frontier(example(1, {"missing": {"p": None}}))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["threshold_bp"])
