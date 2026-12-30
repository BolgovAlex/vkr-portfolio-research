import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engine as e

m = e.learn


def direct(samples):
    y = [label for row, label in samples]
    start = Fraction(sum(y), len(y))
    remaining = [z - start for z in y]
    trees = []
    for _ in range(4):
        options = []
        for lag, cut in m.GRID:
            left = [x[lag] <= cut for x, label in samples]
            count = sum(left)
            if count in (0, len(y)):
                continue
            a = sum(r for v, r in zip(left, remaining, strict=True) if v) / count
            b = sum(r for v, r in zip(left, remaining, strict=True) if not v) / (
                len(y) - count
            )
            pred = [a if v else b for v in left]
            loss = sum((u - v) ** 2 for u, v in zip(remaining, pred, strict=True))
            options.append((loss, lag, cut, count, a, b, pred))
        if not options:
            break
        _, lag, cut, n, a, b, pred = min(options)
        trees.append((lag, cut, n, a, b))
        remaining = [v - u / 2 for u, v in zip(pred, remaining, strict=True)]
    return start, trees


class Tests(unittest.TestCase):
    def test_exact(self):
        rows = [
            ({l: (i * 17 + l * 37) % 600 - 40 for l in m.LAGS}, i * i % 413 - 20)
            for i in range(34)
        ]
        self.assertEqual(m.fit([m.block(rows[:11]), m.block(rows[11:])]), direct(rows))

    def test_tied(self):
        x = [(dict.fromkeys(m.LAGS, v), a) for v, a in [(0, 2), (1, 4), (1, 3)]]
        model = m.fit([m.block(x)])
        self.assertEqual(model[1][0][:3], (1, 0, 1))
        self.assertEqual(model, direct(x))
        self.assertEqual(m.fit([m.block(x[1:])]), (Fraction(7, 2), []))
        self.assertEqual(m.ranked({"B": 1, "A": 1}), ["A", "B"])

    def test_negative_floor(self):
        self.assertEqual(m.change(9998, 10001), -3)
        self.assertEqual(m.change(77, 77), 0)

    def test_prefix(self):
        t = 72
        history = m.Rolling()
        with patch.object(e.tape, "outcome", side_effect=AssertionError):
            for i in range(t):
                e.add_signal(history, i)
            with self.assertRaises(ValueError):
                history.forecast()
            e.add_signal(history, t)
            state = {
                "step": 71,
                "cash": 12345600000,
                "old": {"T002": 4},
                "marks": {"T002": e.tape.signal(t)["marks"]["T002"]},
                "claims": {"071/D/T002": 120000},
            }
            prefix = history.forecast()
            original = e.tape.signal

            def modified(i):
                if i > t:
                    raise AssertionError("access to future")
                return {**original(i), "h": (), "b": ()}

            with patch.object(e.tape, "signal", side_effect=modified):
                second = e.forecast(t)
                self.assertEqual(prefix, second)
                for model in "HBM":
                    plan = e.plan(state, prefix[0], model)
                    self.assertEqual(plan, e.plan(state, second[0], model))
                    self.assertEqual(plan[0]["opening"], 12345720000)
                self.assertEqual(history.step, t)
                with self.assertRaises(ValueError):
                    e.plan({**state, "claims": {"072/S/T000": 125}}, prefix[0], "M")

    def test_bad_step(self):
        with self.assertRaises(ValueError):
            e.forecast(71)
        with self.assertRaises(ValueError):
            e.forecast(600)
        with self.assertRaises(ValueError):
            m.Rolling().add(1, [], {})
