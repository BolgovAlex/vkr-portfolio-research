"""Авторские проверки потолков и первой потери гарантии R199"""

from copy import deepcopy
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r199 import feed
from r199.results.astra import api


def state(marks, old, cash, buys, claims=0) -> dict:
    equity = sum(q * marks[k] * feed.CENT for k, q in old.items())
    return dict(step=72, marks=marks, old=old, cash=cash, claims=claims,
                nav=cash + claims + equity, buys=buys)


class BoundsTest(unittest.TestCase):
    def test_grid_and_separate_maxima(self):
        rows = api.study()["cases"]
        self.assertEqual(len(rows), 36)
        for key, s, r in feed.cases():
            with self.subTest(case=key):
                v = rows[key]
                x = feed.initial(s)
                first = v["first_bad_bp"]
                self.assertEqual(v["initial_ok"], feed.evaluate(s, r, x)["ok"])
                self.assertFalse(feed.evaluate(s, first, x)["ok"])
                if first:
                    self.assertTrue(feed.evaluate(s, first - 1, x)["ok"])
                if not v["feasible"]:
                    self.assertFalse(feed.evaluate(s, r, {})["ok"])
                    self.assertIsNone(v["upper"])
                    self.assertIsNone(v["upper_turnover"])
                    continue
                u = v["upper"]
                for k, order in x.items():
                    n = u.get(k, 0)
                    self.assertTrue(feed.evaluate(s, r, {k: n} if n else {})["ok"])
                    if n < order:
                        self.assertFalse(feed.evaluate(s, r, {k: n + 1})["ok"])
                self.assertEqual(v["attained"], feed.evaluate(s, r, u)["ok"])
                self.assertEqual(v["upper_turnover"], -feed.objective(s, u)[0])

    def test_first_bad_and_corner(self):
        s = next(s for k, s, _ in feed.cases() if k == "B/full/100")
        original = deepcopy(s)
        v = api.bounds(s, 100)
        self.assertEqual(s, original)
        self.assertEqual((v["radius_bp"], v["first_bad_bp"]), ("13424/1175", 12))
        self.assertEqual(v["binding"], ["TEST_H"])
        self.assertEqual(v["upper_turnover"], 585_250_000)
        self.assertFalse(v["attained"])
        self.assertEqual(v["failed"], ["TEST_C"])
        # Угол с ростом TEST_C на 1% и падением остальных на 1%
        values = {
            k: (s["old"].get(k, 0) + v["upper"].get(k, 0)) * price * 100
            for k, price in s["marks"].items()
        }
        spent = sum(n * s["buys"][k][1] * 10003 for k, n in v["upper"].items())
        c = 101 * values["TEST_C"]
        other = 99 * (sum(values.values()) - values["TEST_C"])
        nav = s["cash"] - spent + s["claims"] + c + other
        self.assertEqual(nav - 10 * c, -5_344_141)

    def test_certificate_for_four_incompatible_vectors(self):
        checked = {}
        for key, s, r in feed.cases():
            v = api.bounds(s, r)
            if not v["feasible"] or v["attained"]:
                continue
            u = v["upper"]
            bad = v["failed"]
            cut = {k: n - int(k in bad) for k, n in u.items()}
            plan = feed.evaluate(s, r, cut)
            self.assertTrue(plan["ok"])
            gap = v["upper_turnover"] - plan["turnover"]
            # Даже все снятие в соседних именах не устранит дефицит
            rate = max(Q(feed.objective(s, {k: 1})[1], s["marks"][k] * feed.CENT) - 1
                       for k in u)
            margins = feed.evaluate(s, r, u)["margins"]
            for k in bad:
                self.assertLess(margins[k] + (r + feed.DEN * rate) * gap, 0)
            checked[key] = plan["turnover"]
        self.assertEqual(checked, {
            "B/full/100": 582_250_000, "H/full/100": 574_450_000,
            "B/full/500": 571_000_000, "H/full/500": 563_200_000,
        })

    def test_touch_and_inherited_constraint(self):
        s = state({"TEST_X": 100, "TEST_Y": 1}, {"TEST_X": 1}, 9_090_000, {})
        v = api.bounds(s, 100)
        self.assertEqual((v["radius_bp"], v["first_bad_bp"]), ("100", 101))
        self.assertTrue(v["attained"])
        self.assertEqual((v["upper"], v["upper_turnover"]), ({}, 0))
        self.assertFalse(api.bounds(s, 101)["feasible"])
        s["buys"] = {"TEST_Y": [1, 1]}
        self.assertEqual(api.bounds(s, 100)["upper"], {})
        self.assertEqual(api.bounds(s, 99)["upper"], {"TEST_Y": 1})

    def test_cash_overlap_and_partial_fills(self):
        names = ("TEST_X", "TEST_Y")
        s = state(dict.fromkeys(names, 2), {"TEST_X": 1}, 60_018,
                  {k: [2, 3] for k in names}, 1_000_000)
        v = api.bounds(s, 500)
        self.assertEqual(v["first_bad_bp"], 0)
        self.assertEqual(v["upper"], dict.fromkeys(names, 2))
        self.assertEqual(v["failed"], ["CASH"])
        # Прямой расчет всех частичных ответов на очередь из одной X и одной Y
        for px, py in product(range(4), repeat=2):
            cash = s["cash"] - (px + py) * 10003
            self.assertGreaterEqual(cash, 0)
            for x, y in product((95, 105), repeat=2):
                vx = (1 + int(px > 0)) * 20_000 * x
                vy = int(py > 0) * 20_000 * y
                nav = (cash + s["claims"]) * 100 + vx + vy
                self.assertGreaterEqual(nav, 10 * max(vx, vy))
                self.assertGreaterEqual(4 * nav, 5 * (vx + vy))
        self.assertEqual(feed.evaluate(s, 500, dict.fromkeys(names, 1))["free"], 0)

    def test_total_and_missing_data(self):
        old = {f"TEST_{i}": 1 for i in range(8)}
        s = state({**dict.fromkeys(old, 950), "TEST_X": 400}, old, 24 * feed.USD,
                  {"TEST_X": [1, 400]})
        v = api.bounds(s, 0)
        self.assertEqual(v["binding"], ["TOTAL"])
        self.assertEqual(v["upper"], {})
        empty = api.bounds(state({}, {}, feed.USD, {}), 9999)
        self.assertIsNone(empty["first_bad_bp"])
        self.assertTrue(empty["first_bad_reason"])
        self.assertEqual(api.bounds(dict(s, marks={}), 0)["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.bounds(s, True)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.bounds(dict(s, buys={"TEST_X": [1, 399]}), 0)


if __name__ == "__main__":
    unittest.main()
