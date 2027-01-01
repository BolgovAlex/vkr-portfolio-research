"""Вымышленные проверки оборота, двойственной границы и публикации"""

from fractions import Fraction as Q
from math import log
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r159 import feed
from r159.results.astra import api, run


def _row(a, b, d=1.0, alpha=0.5):
    return dict(a=a, b=b, d=d, alpha=alpha)


class OracleTests(unittest.TestCase):
    def check_value(self, rows, expected, support):
        actual = api.oracle(rows)
        self.assertEqual(set(actual), {"lower", "upper", "residual", "support"})
        self.assertEqual(actual["support"], support)
        self.assertEqual(actual["residual"], 0)
        self.assertLessEqual(actual["lower"], actual["upper"])
        for key in ("lower", "upper"):
            self.assertIs(type(actual[key]), float)
            self.assertAlmostEqual(actual[key], expected, delta=1e-14)

    def test_compulsory_losses(self):
        rows = [_row(1, .5), _row(.75, .25)]
        x, price = api._allocate(list(map(api._term, rows)), Q(1))
        self.assertEqual(x, [Q(3, 4), Q(1, 4)])
        self.assertEqual(price, Q(-4, 5))
        self.check_value(rows, log(25 / 24) / 2, 2)

    def test_weighted_budget_and_full_calendar(self):
        rows = [_row(1, 2, .5, 1), _row(1, 1.25, 1, .25), _row(.875, .875, 0)]
        # Доля fixed равна 1/2, дополнительный расход равен 3/4
        expected = (log(2 / 1.5) + log(1.0625 / 1.125)) / 3
        self.check_value(rows, expected, 2)
        self.check_value(rows[::-1], expected, 2)

    def test_zero_price_and_exact_ties(self):
        rows = [_row(1, 2), _row(1, 1), _row(1, .5)]
        self.check_value(rows, (log(2 / 1.5) + log(1 / .75)) / 3, 2)
        self.check_value([_row(1, 2)] * 4, 0, 0)
        self.check_value([_row(1, 1)] * 4, 0, 0)

    def test_plateau_and_coincident_breakpoints(self):
        for second in (1.25, 1.5):
            rows = [_row(1, 2), _row(1, second)]
            x, price = api._allocate(list(map(api._term, rows)), Q(1))
            self.assertEqual(x, [1, 0])
            self.assertGreaterEqual(price, second - 1)
            self.assertLessEqual(price, .5)
            self.check_value(rows, (log(2 / 1.5) - log((1 + second) / 2)) / 2, 2)

    def test_extreme_budgets_and_fixed_dates(self):
        for share in (0, 1):
            self.check_value([_row(1, b, 1, share) for b in (.5, 2)], 0, 0)
        self.check_value([_row(1.1, 1.1, 0)], 0, 0)

    def test_bad_or_missing_inputs(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            api.oracle([dict(alpha=.2, d=1)])
        for rows in ([], [_row(0, 1)], [_row(1, 2, 0)], [_row(1, 2, 1, 1.1)]):
            with self.assertRaisesRegex(ValueError, "STOP"):
                api.oracle(rows)

    def test_publication_and_threshold_before_rounding(self):
        raw = dict(lower=feed.DELTA + 1e-12, upper=feed.DELTA + 2e-12,
                   residual=0., support=10)
        values, decision = run._public(raw, True)
        self.assertEqual(decision, "YES")
        self.assertLess(values["lower"], feed.DELTA)
        self.assertGreaterEqual(values["upper"], raw["upper"])
        self.assertEqual(set(values), {"certified", "lower", "upper", "support"})
        self.assertIs(values["certified"], True)
        raw["lower"] = feed.DELTA - 1e-12
        self.assertEqual(run._public(raw, True)[1], "UNKNOWN")
        raw["upper"] = raw["lower"]
        self.assertEqual(run._public(raw, True)[1], "NO")

    def test_calendar_certificate_and_public_rounding(self):
        # У 65 искусственных пар R = 3/4 на пару, оптимум 5/8 и 1/8
        rows = []
        for i in range(270):
            if i >= 130:
                s = _row(1, 1, 0)
            elif i % 2:
                s = _row(.75, .25, 1, .5)
            else:
                s = _row(1, .5, 1, .25)
            shares = dict(joint=s["alpha"], fixed=.375, past=.875)
            net = {k: log(s["a"] + l * (s["b"] - s["a"])) for k, l in shares.items()}
            rows.append(dict(s, day=f"M{i:06d}", dh=1, db=-.25, net=net))

        expected = 65 * log(121 / 117) / 270
        self.check_value(rows, expected, 130)
        result, verdict = run._measure(rows)
        self.assertEqual(verdict, "YES")
        self.assertLessEqual(result["lower"], expected)
        self.assertGreaterEqual(result["upper"], expected)
        self.assertTrue(result["certified"])
        self.assertEqual(result["support"], 130)

    def test_sparse_recovered_difference(self):
        # Отличия от нуля велики, но вычитание раскрывает всего четыре месяца
        series = [[0] * 10, [1] * 10, [2] * 4 + [1] * 6]
        self.assertFalse(run._safe(series))
        raw = dict(lower=.02, upper=.02000000001, residual=0., support=10)
        result, decision = run._public(raw, run._safe(series))
        self.assertIsNone(result["lower"])
        self.assertIsNone(result["upper"])
        self.assertEqual(decision, "SUPPRESSED")
        series[-1][4] = 2
        self.assertTrue(run._safe(series))
