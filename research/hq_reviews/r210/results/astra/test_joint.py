"""Независимая сверка границ и проверки порядка расчета денег"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r210 import feed
from r210.results.astra.api import joint, study


def remaining(c, rate, before):
    """Пересчитываем минимум на сигнале напрямую, без слияния ценовых ступеней"""
    points = []
    for book, rows in c["signals"].items():
        for row in rows:
            balance = row["cash"] - row["reserve"]
            for g in c["groups"].values():
                due = g["date"] if g["d"] == 1 else g["settled"]
                if due > row["signal"] or book not in g["qty"]:
                    continue
                cap = min(g["d"] * (x - g["p"]) for x in g["limits"].values())
                ticks = (rate.numerator * g["p"] - int(before)) // (10_000 * rate.denominator)
                balance -= g["qty"][book] * min(cap, ticks) * (10_000 + 3 * g["d"])
            points.append((balance, row["signal"], book))
    return min(points)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_primary(self):
        cases = self.result["cases"]
        self.assertEqual(len(cases), 15)
        self.assertEqual(cases["B-H/0"]["threshold_bp"], "4375/947")
        self.assertEqual(cases["B-H/50"]["threshold_bp"], "14000/1293")
        self.assertEqual(cases["B-H/0"]["first_signal"], "2020-11-30")
        self.assertFalse(cases["B-H/25"]["levels"]["10"]["both"])
        self.assertTrue(cases["B-H/50"]["levels"]["10"]["both"])
        self.assertTrue(cases["H-M/0"]["levels"]["10"]["both"])
        self.assertEqual(self.result["summary"]["B-H"]["required_at_10"], 424_978_762)

    def test_all_thresholds(self):
        for pair in feed.PAIRS:
            c: dict = feed.comparison(pair)
            balance, _, _ = remaining(c, Fraction(10), False)
            self.assertEqual(max(0, -balance), self.result["summary"][pair]["required_at_10"])
            for b in feed.BUFFERS:
                r = self.result["cases"][f"{pair}/{b}"]
                self.assertEqual(r["binding"], "CASH")
                bp = Fraction(r["threshold_bp"])
                self.assertLess(bp, Fraction(r["sign_bp"]))
                buffer = b * 10_000_000
                self.assertGreaterEqual(remaining(c, bp, True)[0] + buffer, 0)
                balance, date, book = remaining(c, bp, False)
                self.assertLess(balance + buffer, 0)
                self.assertEqual((date, book), (r["first_signal"], r["first_book"]))
                if b == 0:
                    for level, prior in c["levels"].items():
                        self.assertEqual(r["levels"][str(level)]["both"], prior["both"] == "True")

    def test_panel(self):
        p = self.result["panel"]
        self.assertEqual(set(p), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual((len(p["rows"]), len(p["columns"])), (5, 4))
        for row in [p["columns"], *p["rows"]]:
            self.assertEqual(len(row), 4)
            self.assertTrue(all(isinstance(v, str) and v for v in row))
        self.assertEqual(p["rows"][3], ["500,00", "10,828", "10,828", "22,068"])


def sample(last):
    # На раннем сигнале ровно хватает на покупку, продажа зачисляется на позднем
    return dict(delta=20_000, threshold="1", left="B", right="H", groups={
        "buy": dict(d=1, p=10_000, cap=2, date="2020-01-02", qty={"B": 1}),
        "sell": dict(d=-1, p=10_000, cap=2, date="2020-01-02", qty={"B": 1},
                     settled="2020-01-06"),
    }, signals={
        "B": [dict(signal="2020-01-03", slack=10_003), dict(signal="2020-01-06", slack=last)],
        "H": [dict(signal="2020-01-03", slack=0)]
    })


class Edges(unittest.TestCase):
    def test_equality_and_joint_tick(self):
        tied = joint(sample(19_999), 0)
        self.assertEqual((tied["binding"], tied["cash_bp"], tied["first_signal"]),
                         ("BOTH", "1", "2020-01-06"))
        exact = joint(sample(20_000), 0)
        self.assertEqual((exact["binding"], exact["cash_bp"]), ("SIGN", "2"))
        self.assertEqual(exact["levels"]["1"], dict(sign=False, funded=True, both=False))
        self.assertIsNone(exact["first_book"])

    def test_no_crossing(self):
        c = dict(sample(20_000), delta=50_000, threshold=None)
        r = joint(c, 10)
        self.assertEqual(r["binding"], "NONE")
        self.assertIsNone(r["threshold_bp"])
        self.assertTrue(all(x["both"] for x in r["levels"].values()))
