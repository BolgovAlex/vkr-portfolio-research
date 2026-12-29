"""Проверки простых оценок на истории, доступной до закрытия."""

import importlib.util
import unittest
from pathlib import Path
from statistics import mean

spec = importlib.util.spec_from_file_location("r86_baseline", Path(__file__).with_name("mask.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Tests(unittest.TestCase):
    def test_short(self):
        self.assertEqual(m.estimates([72]), (72, None))
        self.assertEqual(m.estimates([1, 2, 3, 4]), (4, None))
        self.assertEqual(m.estimates([None, 1, 2, 3, 4, 5]), (5, 15))

    def test_gap(self):
        self.assertEqual(m.estimates([90, 97, None, 80, 100]), (100, None))
        self.assertEqual(m.estimates([90, 97, 96, 80, None]), (None, None))
        with self.assertRaises(ValueError):
            m.price(dict(status="CONDITIONAL", cents="0"))
        with self.assertRaises(ValueError):
            m.price(dict(status="UNKNOWN", cents="1"))

    def test_cut(self):
        def sequence(prices):
            out = []
            history = [31]
            for p in prices:
                out.append(m.estimates(history))
                history.append(p)
            return out

        self.assertEqual(sequence([6, 7, 5, 4, 3, 1])[:5], sequence([6, 7, 5, 4, 900]))

    def test_tape(self):
        data = m.load()
        # Иная запись тех же окон - проверка всех масок через сдвиг индексов
        marks = {
            (r["year"], r["signal"], r["security_id"]): m.price(r)
            for r in m.read(m.HQ / "r82/shared/marks.csv")
        }
        byid = {k: [None] * 4 + [v] for k, v in marks.items()}
        sums = []
        for r in data:
            xs = byid[r["year"], r["signal"], r["security_id"]]
            self.assertEqual(xs[-1], r["prev_cents"])
            window = [xs[-j] for j in range(1, 6)]
            self.assertEqual(sum(window) if None not in window else None, r["sum5_cents"])
            if r["close_cents"] and None not in window:
                sums.append(tuple(10000 * abs(v / r["close_cents"] - 1) for v in (xs[-1], mean(window))))
            xs.append(r["close_cents"])
        refs = [r for r in m.scores(data) if r["year"] == "BOTH" and r["sample"] == "ALL"]
        self.assertEqual([r["mae_bp"] for r in refs], [f"{mean(a):.6f}" for a in zip(*sums)])
        self.assertEqual(len(sums), 14214)


if __name__ == "__main__":
    unittest.main()
