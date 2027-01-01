"""Авторские проверки границ продаж на общей сетке и вымышленных краях"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r196 import feed
from r196.results.astra import api


def singles(marks, cash):
    return {
        "step": 72,
        "cash": cash,
        "claims": {},
        "old": dict.fromkeys(marks, 1),
        "marks": marks,
        "active": list(marks),
        "nav": cash + sum(marks.values()) * feed.CENT,
    }


def margins(result) -> dict[str, int]:
    values = result["margins"]
    assert isinstance(values, dict)
    return values


class BoundsTest(unittest.TestCase):
    def test_grid_and_proof_at_upper_turnover(self):
        rows = api.study()["cases"]
        self.assertEqual(len(rows), 72)
        self.assertEqual(sum(v["lower"] == v["upper"] for v in rows.values()), 68)
        self.assertEqual(sum(v["least"] == "NO" for v in rows.values()), 4)
        self.assertTrue(all(v["certified"] for v in rows.values()))
        groups = [v for k, v in rows.items() if k.endswith("/100")]
        self.assertEqual(len(groups), 18)
        self.assertEqual(sum(v["base_ok"] for v in groups), 12)
        for key, s, rule, r, base in feed.cases():
            v = rows[key]
            lo, hi = v["lower"], v["upper"]
            if r == 0:
                self.assertEqual(lo, base)
            if r == 100:
                self.assertEqual(lo, hi)
                self.assertEqual(hi, base if v["base_ok"] else {**base, "TEST_B": 1})
            self.assertTrue(feed.evaluate(s, rule, r, hi)["ok"])
            self.assertEqual(feed.objective(s, lo)[0], v["lower_turnover"])
            self.assertEqual(feed.objective(s, hi)[0], v["upper_turnover"])
            if lo == hi:
                continue
            self.assertEqual(r, 500)
            lower = feed.evaluate(s, rule, r, lo)
            self.assertFalse(lower["ok"])
            # Отдельная достижимость каждой координаты нижней границы
            for i, n in s["old"].items():
                if lo.get(i, 0) == n:
                    continue
                keep_i = {k: q for k, q in s["old"].items() if k != i}
                if i in lo:
                    keep_i[i] = lo[i]
                self.assertTrue(feed.evaluate(s, rule, r, keep_i)["ok"])
            # Прямая сверка по запасам feed на нижнем плане
            for i, q in hi.items():
                extra = q - lo.get(i, 0)
                if extra:
                    self.assertEqual(extra, 1)
                    gap = v["upper_turnover"] - v["lower_turnover"]
                    self.assertLess(margins(lower)[i] + r * gap, 0)

    def test_one_percent_half(self):
        s = next(s for k, s, *_ in feed.cases() if k == "H/half/caps/100")
        original = deepcopy(s)
        v = api.bounds(s, "caps", 100)
        self.assertEqual(s, original)
        self.assertEqual(v["lower"], {"TEST_A": 1, "TEST_B": 1})
        self.assertEqual(v["upper_turnover"], 109_700_000)
        # Даже после продажи всех A одиночная B при росте на 1% слишком велика
        only_b = feed.evaluate(s, "caps", 100, {"TEST_A": 10})
        self.assertEqual(margins(only_b)["TEST_B"], -42_322_670_000)

    def test_incomparable_sales(self):
        s = singles({"TEST_A": 300, "TEST_B": 200}, 25_280_000)
        v = api.bounds(s, "caps", 100)
        self.assertEqual(v["lower"], {})
        self.assertEqual(v["least"], "NO")
        self.assertFalse(v["certified"])
        self.assertFalse(feed.evaluate(s, "caps", 100, {})["ok"])
        self.assertEqual(v["upper"], {"TEST_A": 1})
        other = feed.evaluate(s, "caps", 100, {"TEST_B": 1})
        self.assertTrue(other["ok"])
        self.assertEqual(margins(other)["TEST_A"], 94_000_000)
        self.assertEqual((other["turnover"], v["upper_turnover"]), (2 * feed.USD, 3 * feed.USD))
        # Один цент точно приводит к касанию, выход все равно обязателен
        self.assertEqual(api.bounds(s, "caps", 100, feed.CENT)["upper"], {})
        s["active"] = ["TEST_A"]
        self.assertEqual(api.bounds(s, "exit", 100, feed.CENT)["lower"], {"TEST_B": 1})

    def test_harmful_neighbor_and_total(self):
        s = singles({"TEST_A": 200, "TEST_B": 100}, 7 * feed.USD)
        v = api.bounds(s, "caps", 0)
        self.assertEqual(v["lower"], s["old"])
        self.assertEqual(v["lower"], v["upper"])
        many = singles({f"TEST_{i}": 900 for i in range(9)}, 19 * feed.USD)
        v = api.bounds(many, "caps", 100)
        self.assertEqual(v["least"], "NO")
        self.assertEqual(v["upper_turnover"], 9 * feed.USD)
        self.assertTrue(feed.evaluate(many, "caps", 100, v["upper"])["ok"])

    def test_empty_and_invalid_inputs(self):
        s = singles({}, feed.USD)
        self.assertEqual(api.bounds(s, "exit", 9999)["upper"], {})
        self.assertEqual(api.bounds(s, None, 100)["status"], "UNKNOWN")
        self.assertEqual(api.bounds({}, "caps", 100)["status"], "UNKNOWN")
        for r, deposit in ((True, 0), (10000, 0), (-1, 0), (0, False), (10, 1)):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.bounds(s, "caps", r, deposit)


if __name__ == "__main__":
    unittest.main()
