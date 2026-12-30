"""Авторские проверки без восстановления индивидуальных строк"""

import importlib.util
import unittest
from collections import defaultdict
from itertools import product
from pathlib import Path


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
api = run.api


def counts(full, missing, complete, sub=None):
    a, b, good = full
    if sub is None:
        inner = ("", "", "", "")
    else:
        n, m, ok = sub
        inner = tuple(map(str, (n+m+ok, n+m, n, m)))
    return dict(full=str(a+b+good), full_incomplete=str(a+b), full_no_positive=str(a),
                p_features=str(missing+complete), p_label=str(complete),
                p60=inner[0], p60_incomplete=inner[1], p60_no_positive=inner[2],
                p60_incomplete_positive=inner[3])


def boxes(lo, hi):
    return product(*(range(a, b+1) for a, b in zip(lo, hi)))


class TestBounds(unittest.TestCase):
    def test_all_small_group_tables(self):
        # Независимый перебор неотрицательных ячеек таблицы вложенных групп
        for full in product(range(4), repeat=3):
            for sub in [None, *boxes((0, 0, 0), full)]:
                allowed = defaultdict(set)
                for x, y, z in boxes(sub or (0, 0, 0), full):
                    allowed[x+y, z].add(x)
                for (m, label), feasible in allowed.items():
                    row = counts(full, m, label, sub)
                    r = api.overlap(row)
                    self.assertEqual(r["missing"], m)
                    self.assertEqual(r["p60_no_positive"], sub[0] if sub else None)
                    self.assertEqual(set(range(r["low"], r["high"]+1)), feasible)

    def test_two_different_attained_bounds(self):
        row = counts((9, 8, 11), 9, 7, (3, 2, 5))
        self.assertEqual(api.overlap(row), dict(missing=9, low=3, high=7, p60_no_positive=3))
        self.assertEqual(api.partition(row, 3)["p9_only"], (0, 4, 2))
        self.assertEqual(api.partition(row, 7)["outside"], (2, 6, 4))
        for x in (2, 8):
            with self.assertRaises(ValueError):
                api.partition(row, x)

    def test_no_p60_and_tight_outside_capacity(self):
        row = counts((11, 3, 6), 13, 6)
        self.assertEqual(api.overlap(row),
                         dict(missing=13, low=10, high=11, p60_no_positive=None))
        self.assertNotIn("p60", api.partition(row, 10))
        self.assertEqual(api.partition(row, 10)["outside"], (1, 0, 0))
        self.assertEqual(api.overlap(counts((0, 0, 5), 0, 5, (0, 0, 0)))["p60_no_positive"], 0)

    def test_inconsistent_aggregates(self):
        row = counts((6, 4, 5), 6, 3, (3, 2, 3))
        for bad in (dict(full_no_positive="12"), dict(p_label="6"), dict(p_features="16"),
                    dict(p60=""), dict(p60_incomplete_positive="1"), dict(p_label="-1"),
                    dict(p_label="2"), dict(p_label="3.0"), dict(full=None)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                api.overlap(dict(row, **bad))
        with self.assertRaises(ValueError):
            api.overlap({})
        # Вне p9 мест меньше, чем неполных изменений
        with self.assertRaises(ValueError):
            api.overlap(counts((5, 3, 2), 5, 4))


class TestMinimum(unittest.TestCase):
    def test_all_small_histograms(self):
        for sizes in product(range(4), repeat=3):
            histogram = dict(zip((1, 3, 5), sizes))
            total = sum(k*v for k, v in histogram.items())
            budgets = [(a+b+c, a+3*b+5*c) for a, b, c in boxes((0, 0, 0), sizes)]
            for pct in (50, 80, 95, 100):
                expected = min(k for k, used in budgets if 100*used >= pct*total)
                r = api.minimum_repairs(histogram, pct)
                self.assertEqual(r["minimum"], expected)
                if expected:
                    self.assertEqual(r["one_less"], max(u for k, u in budgets if k == expected-1))
                    self.assertLess(100*r["one_less"], pct*total)
                    self.assertGreaterEqual(100*r["covered"], pct*total)

    def test_no_fractional_pair_and_no_overcount(self):
        self.assertEqual(api.minimum_repairs({60: 1, 20: 3}, 50)["minimum"], 1)
        self.assertEqual(api.minimum_repairs({60: 1, 20: 3}, 80)["minimum"], 3)
        for bad in ({61: 1}, {20: -1}, {0: 1}, {1: True}):
            with self.assertRaises(ValueError):
                api.minimum_repairs(bad, 50)


class TestWide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = run.read(HERE.parents[1] / "shared" / "wide.csv")
        cls.summary, cls.tables = run.analyze(cls.raw)
        cls.months = cls.tables["months"]
        cls.windows = cls.tables["windows"]

    def test_missing_histories_and_equality_on_panel(self):
        for j, r in enumerate(self.raw):
            x = api.overlap(r)
            if j < 9:
                self.assertTrue(all(v is None for v in x.values()))
                continue
            self.assertEqual(r["p_features"], r["full"])
            self.assertEqual(x["missing"], int(r["full_incomplete"]))
            self.assertEqual(x["low"], int(r["full_no_positive"]))
            self.assertEqual(x["high"], x["low"])
            self.assertEqual(x["p60_no_positive"] is None, j < 60)
            if j >= 60:
                self.assertEqual(x["p60_no_positive"],
                                 int(r["p60_incomplete"]) - int(r["p60_incomplete_positive"]))

    def test_first_complete_and_last_admissible_month(self):
        w = self.windows
        self.assertEqual(w[60]["p60_current"], 590)
        self.assertEqual(w[69]["usable_months"], 59)
        self.assertIsNone(w[69]["missing"])
        self.assertEqual((w[70]["status"], w[70]["month"], w[70]["first"], w[70]["last"]),
                         ("FULL", "1977-11", "1972-10", "1977-09"))
        self.assertEqual((w[70]["p60_months"], w[70]["missing"]), (9, 1111))
        self.assertEqual((w[300]["first"], w[300]["last"]), ("1991-12", "1996-11"))
        self.assertEqual(w[-1]["last"], "2021-10")
        self.assertEqual(sum(r["status"] == "FULL" for r in w), 530)

    def test_no_leakage_or_future_exclusion(self):
        t = 300
        altered = [m.copy() for m in self.months]
        for j in (t-62, t-1, t, t+1):
            altered[j].update(missing=None, p_label=None, last_only=None, high=None)
        self.assertEqual(run.window(altered[:t+1], t), self.windows[t])
        for j in (t-61, t-2):
            changed = altered.copy()
            changed[j] = dict(changed[j], missing=None)
            self.assertEqual(run.window(changed, t)["status"], "SHORT_WINDOW")
        altered[t-2]["end"] = altered[t]["signal"]
        with self.assertRaises(ValueError):
            run.window(altered, t)

    def test_group_integrity_and_calendar(self):
        with self.assertRaises(ValueError):
            run.month_facts(dict(self.raw[305], prior_break="0"))
        with self.assertRaises(ValueError):
            run.validate_calendar(self.raw[:200] + self.raw[201:])
        with self.assertRaises(ValueError):
            run.validate_calendar(self.raw[:200] + [self.raw[199]] + self.raw[201:])

    def test_weights_and_margins_by_calendar_formula(self):
        for h in run.HORIZONS:
            start = max(70, 600 - 12*h)
            for i, m in enumerate(self.months):
                expected = max(0, min(599, i+61) - max(start, i+2) + 1)
                self.assertEqual(m[f"w{h}"], expected)
            levels = [v for v in self.tables["levels"] if v["years"] == h]
            pairs, uses = levels
            self.assertEqual(pairs["months"], 600-start+59)
            self.assertEqual(uses["total_weight"], (600-start)*60)
            self.assertEqual(uses["missing"], sum(w["missing"] for w in self.windows[start:]))
            self.assertEqual(uses["p60_no_positive"] is None, h in (40, 50))
            self.assertEqual(uses["last_only"] is None, h in (40, 50))
            self.assertEqual(uses["residual_floor"], uses["positive_low"] +
                             uses["observed_prior_break"] + uses["observed_last_no_ret"])
            self.assertLess(2*uses["end_price_cap"], uses["missing"])

    def test_distinct_pairs_and_repeated_uses(self):
        pairs, uses = self.tables["levels"][:2]
        self.assertEqual((pairs["missing"], pairs["low"], pairs["last_only"]), (12739, 7145, 43))
        self.assertEqual((uses["missing"], uses["low"], uses["last_only"]), (677168, 389374, 2360))
        self.assertEqual(self.summary["calendar_1997_2021_p60"]["last_only"], 36)
        self.assertEqual(uses["windows_with_observed_last_only"], 300)
        self.assertEqual(uses["end_price_cap"], 196996)
        self.assertEqual(self.tables["levels"][-1]["observed_last_only"], 4009)

    def test_minimum_certificates(self):
        repaired = self.tables["repairs"]
        self.assertEqual([x["minimum"] for x in repaired[:3]], [5644, 9029, 11055])
        self.assertEqual([repaired[2][f] for f in ("cutoff", "tied", "take")], [35, 63, 19])
        for record in repaired:
            self.assertLess(record["one_less"], record["target"])
            self.assertLessEqual(record["target"], record["covered"])
            self.assertLessEqual(record["take"], record["tied"])
            self.assertEqual(record["minimum"], record["take"] + record["heavier_pairs"])
