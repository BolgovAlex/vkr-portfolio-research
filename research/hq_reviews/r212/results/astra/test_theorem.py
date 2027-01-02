"""Края модели и сверка границ R212"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r212 import feed
from r212.results.astra.api import _capital, _decision, study


def solution(y, kept, exit_share, f):
    # Один выпуск в новом списке, остальная прежняя позиция ликвидируется
    sign = 1 if y * (1 - f * exit_share) >= kept else -1
    t = (exit_share + sign * (y - kept)) / (1 + sign * f * y)
    a = 1 - f * t
    return a, t


def artificial(rows):
    def totals(bp):
        nav, flow = D(100_000), D(0)
        for y, kept, exited in rows:
            a, t = solution(y, kept, exited, D(bp) / feed.BP)
            nav *= a
            flow += t
        return dict(nav=nav, turnover=flow)

    account = totals(3)
    account["archive"] = {"FREE": dict(totals(0), fee_bp=0, slip_bp=0)}
    account["bands"] = {str(b): feed.band(account, len(rows), b) for b in feed.RATES}
    return account, {b: totals(b)["nav"] for b in feed.RATES}


class Edges(unittest.TestCase):
    def test_linear_pieces_and_exits(self):
        with localcontext() as ctx:
            ctx.prec = 60
            kink = D("0.8"), D("0.79995"), D("0.1")
            for bp, buy in ((3, True), (10, False)):
                a, t = solution(*kink, D(bp) / feed.BP)
                self.assertEqual(a * kink[0] > kink[1], buy)
                self.assertLess(abs(t - kink[2] - abs(a * kink[0] - kink[1])), D("1e-50"))
            trials = [kink, (D(".8"), D(0), D(".99")), (D(0), D(0), D(".6")),
                      (D(".8"), D(0), D(0)), (D(".8"), D(".8"), D(0))]
            for rows in [[item] for item in trials] + [trials]:
                account, truth = artificial(rows)
                for bp, (low, high) in _capital(account, len(rows)).items():
                    self.assertLessEqual(low, truth[bp])
                    self.assertLessEqual(truth[bp], high)

    def test_location_of_threshold(self):
        self.assertEqual(_decision(D(0), D(1))["decision"], "UNKNOWN")
        self.assertEqual(_decision(D(1), feed.DELTA)["decision"], "UNKNOWN")
        self.assertEqual(_decision(feed.DELTA, D(5))["decision"], "FAIL")

    def test_counterexample(self):
        # Одна акция за 50 USD покупается в любом случае на счет 100 USD
        before = D(50) / 100
        after = D(50) / (100 - D("0.001") * 50)
        self.assertGreater(after, before)


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_primary(self):
        r = self.result["cases"]["STRICT/H-M"]["levels"]["10"]
        self.assertEqual(r["decision"], "PASS")
        self.assertTrue(D("0.99028") < D(r["mean_bp"]["low"]) < D("0.99029"))
        self.assertTrue(D("0.99452") < D(r["mean_bp"]["high"]) < D("0.99453"))
        self.assertGreater(D(self.result["summary"]["width_ratio"]), D("5.65"))
        panel = self.result["panel"]
        self.assertEqual(panel["rows"][0][:2], ["STRICT", "H-M"])
        self.assertEqual(len(panel["rows"]), 6)
        for row in panel["rows"]:
            self.assertEqual(len(row), len(panel["columns"]))
            self.assertTrue(all(isinstance(x, str) and x for x in row))

    def test_inclusions(self):
        cases = self.result["cases"]
        self.assertEqual(len(cases), 6)
        for c in feed.cases():
            levels = cases[c["id"]]["levels"]
            self.assertEqual(set(levels), set(map(str, feed.RATES)))
            for key, level in levels.items():
                for side in ("left", "right"):
                    box = level[side + "_nav"]
                    lo, hi = D(box["low"]), D(box["high"])
                    band = c[side]["bands"][key]
                    self.assertTrue(D(band["nav_lo"]) <= lo <= hi <= D(band["nav_hi"]))
                    if key in ("0", "3"):
                        known = c[side]["archive"]["FREE"] if key == "0" else c[side]
                        self.assertTrue(lo <= D(known["nav"]) <= hi)
