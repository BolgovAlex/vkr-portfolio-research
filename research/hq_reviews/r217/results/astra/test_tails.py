"""Проверки на искусственных потерях в целой шкале"""

from fractions import Fraction as Q
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r217 import feed
from r217.results.astra.api import _compare, _counters, _record, _tail


def _example(*values):
    return [*values, *([0] * (22 - len(values)))]


def _weights(tail):
    return {i: Q(w, 11 * tail.ties) for i, w in tail.weights}


class TestTails(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("R217_DATA"), "Нужен разрешенный вход")
    def test_direct_count(self):
        # Прямой счет по двум потерям без выбора общих хвостов
        c, = feed.cases()
        loss = [c["books"][k]["loss"] for k in ("H", "M", "B")]
        strict = n = 0
        for starts in feed.selections():
            scores = []
            for series in loss:
                a, b = sorted(map(series.__getitem__, starts))[-2:]
                scores.append(10 * b + a)
            h, m, b = scores
            strict += min(m - h, b - m) > 11 * feed.TOL
            n += 1
        self.assertEqual((n, strict), (376740, 63482))

    def test_strict_inversion(self):
        point = feed.UNIT // 100
        x = _example(20 * point, 10 * point)
        y = _example(0, 19 * point, 10 * point)
        left, right = _tail(x, range(22)), _tail(y, range(22))
        result = _compare(left, right, x, y)
        self.assertEqual(result, (1, -1, 1, False))
        stats = _counters()
        _record(stats, *result)
        _record(stats, *_compare(right, left, y, x))
        self.assertEqual(stats["strict_inversions"], {"on_right": 1, "on_left": 1, "either": 2})
        self.assertEqual(stats["sign_changes"], stats["strict_inversions"])

    def test_tied_cut_and_equal_bounds(self):
        x, y = _example(900, 400, 400, 400), _example(300, 100, 100, 100)
        t = _tail(x, range(22))
        self.assertEqual(_weights(t), {0: Q(10, 11), 1: Q(1, 33), 2: Q(1, 33), 3: Q(1, 33)})
        self.assertEqual(_weights(t), _weights(_tail(x, reversed(range(22)))))
        self.assertEqual(_compare(t, _tail(y, range(22)), x, y), (1, 1, 1, True))

    def test_tied_maximum(self):
        x = _example(3000, 3000, 3000, 2500)
        self.assertEqual(_weights(_tail(x, range(22))), {i: Q(1, 3) for i in range(3)})

    def test_scaled_band_and_zero(self):
        x = [101, 99] + [100] * 20
        y = [0] * 22
        left, right = _tail(x, range(22)), _tail(y, range(22))
        self.assertEqual(_compare(left, right, x, y), (1, 0, 1, False))
        self.assertEqual(_compare(right, left, y, x), (-1, -1, 0, False))
        self.assertEqual(sum(_weights(right).values()), 1)
        x, y = _example(900, 500), _example(0, 500, 900)
        result = _compare(_tail(x, range(22)), _tail(y, range(22)), x, y)
        self.assertEqual(result, (0, -1, 1, False))
        stats = _counters()
        _record(stats, *result)
        self.assertEqual(stats["sign_changes"], {"on_right": 1, "on_left": 1, "either": 1})
        self.assertEqual(stats["strict_inversions"]["either"], 0)
