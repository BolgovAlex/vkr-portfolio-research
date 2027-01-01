"""Проверки на искусственных входах без ленты счетов"""

import sys
import unittest
from fractions import Fraction as Q
from itertools import permutations
from math import prod
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r156 import feed
from r156.results.astra.api import _optimum, _reverse_var, _shrinks, growth
from r156.results.astra.run import _check_choice, _verify_risk


def sample(n, low) -> dict:
    x = (8,) * low + (15,) * (n - low)
    return dict(x=x, y=x, den=100, diff=tuple(a * b - 100 for a, b in zip(x, reversed(x))),
                q_ind=Q(-1, 5), q_max=Q(9, 25), bad_ind=low**2)


class TestGrowth(unittest.TestCase):
    def test_all_permutations_and_risk(self):
        row = sample(5, 1)
        x, y = row["x"], row["y"]
        # Минимум суммы логарифмов проверяем по точному произведению капиталов
        values = []
        for perm in permutations(range(5)):
            g = [Q(x[i] * y[j], 100) for i, j in enumerate(perm)]
            values.append((prod((1 + t) / 2 for t in g), 1 - min(g), prod(g)))
        self.assertEqual(len(values), 120)
        self.assertEqual(len({v[2] for v in values}), 1)
        lowest = min(v[0] for v in values)
        self.assertEqual(lowest, Q(11, 10)**2 * Q(13, 8)**3)
        self.assertEqual(sum(v[0] == lowest for v in values), 96)
        self.assertEqual({q for val, q, _ in values if val == lowest}, {Q(-1, 5)})
        self.assertEqual(max(v[1] for v in values), Q(9, 25))
        self.assertEqual(sum(a * b < 75 for a in x for b in y), 1)
        self.assertEqual(feed.cap(row["q_max"]), Q(25, 36))

    def test_primary_count_and_false_pass(self):
        row = sample(49, 3)
        self.assertEqual(_verify_risk(row), (True, True))
        row.update(lo=Q(1), hi=Q(1), cap_i=Q(1), z_i=Q(1), cap_r=Q(25, 36),
                   z_r=Q(25, 36), changed=True)
        _check_choice(row)
        neutral = dict(diff=(0,) * 49, den=1, q_ind=Q(0), q_max=Q(0))
        got = growth((row, neutral))
        self.assertEqual(got, dict(zero=1, inside=0, full=1, shrunk=1,
                                   reverse_low=1, false_pass=1))
        self.assertTrue(all(type(v) is int for v in got.values()))
        row["z_r"] = Q(1)
        with self.assertRaises(ValueError):
            _check_choice(row)

    def test_derivative_contact_and_neighbours(self):
        mid = Q(1, 2)
        tiny = Q(1, 10**90)
        d = (2, -1)
        self.assertEqual(_optimum(d, 2), "inside")
        self.assertFalse(_shrinks(d, 2, Q(1), mid))
        self.assertFalse(_shrinks(d, 2, Q(1), mid + tiny))
        self.assertTrue(_shrinks(d, 2, Q(1), mid - tiny))
        self.assertFalse(_shrinks(d, 2, mid - tiny, mid - tiny))

    def test_endpoints_and_constant_goal(self):
        self.assertEqual(_optimum((0, 0), 2), "zero")
        self.assertEqual(_optimum((-1, 1), 2), "zero")
        self.assertEqual(_optimum((3, -1), 3), "full")
        self.assertEqual(_optimum((0, -1), 2), "zero")
        self.assertEqual(_optimum((1, 0), 2), "full")

    def test_exact_reverse_quantile_and_touch(self):
        den = 1 << 1400
        d = (-den//4 - 1,) * 2 + (-den//4,) + (0,) * 46
        self.assertEqual(_reverse_var(d, den), Q(1, 4))
        row = dict(diff=d, den=den, q_ind=Q(1, 4), q_max=Q(1, 4) + Q(1, den))
        counts = growth((row,))
        self.assertEqual(counts["false_pass"], 1)
        self.assertEqual(counts["shrunk"], 0)
        row["q_max"] = Q(1, 4)
        self.assertEqual(growth((row,))["false_pass"], 0)

    def test_invalid_inputs(self):
        bad = sample(49, 3)
        bad["diff"] = (-100,) * 49
        with self.assertRaises(ValueError):
            growth((bad,))
        bad = sample(49, 3)
        bad["q_max"] = Q(-1, 2)
        with self.assertRaises(ValueError):
            growth((bad,))


if __name__ == "__main__":
    unittest.main()
