"""Синтетические проверки, только заданные входы и целые пакеты"""

import sys
import unittest
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r150 import feed
from r150.results.astra.api import frontier
from r150.results.astra.run import cases, inspect


def sample(m=(6, 0, 0), n=(5, 4, 2), *, due: str | Q = ".93247", z=None, status="FULL") -> dict:
    return dict(m=m, z=(Q(".01"),) * len(m) if z is None else z,
                due=Q(due), remaining=Q(".75"), e=Q(0),
                plans={"K": dict(status=status, n=n)})


def all_fills(row, n):
    """Прямой перебор фактических исполнений для малого примера"""
    axes = [range(m, t + 1) if m <= t else (t, t + 1)
            for m, t in zip(row["m"], n, strict=True)]
    f = Q(1, 1000)
    for filled in product(*axes):
        diff = [u - m for u, m in zip(filled, row["m"], strict=True)]
        p = sum(z * max(0, a) for z, a in zip(row["z"], diff, strict=True))
        l = row["e"] + sum(z * max(0, -a) for z, a in zip(row["z"], diff, strict=True))
        opening = 1 - row["e"] - sum(z * m for z, m in zip(row["z"], row["m"], strict=True))
        free = opening - (1 + f) * p
        cash = free + (1 - f) * l
        marks = [z * t for z, t in zip(row["z"], filled, strict=True)]
        y, h = sum(marks), max(marks, default=Q(0))
        net = y + cash
        rest = (y - h) * Q(3, 4)
        yield (free, cash + rest - row["due"], cash + (1 - f) * rest - row["remaining"],
               net / 10 - h, net * 4 / 5 - y)


class TestFrontier(unittest.TestCase):
    def test_exact_contact_and_neighbors(self):
        row = sample()
        target = row["plans"]["K"]["n"]
        self.assertGreater(min(feed.scores(row, target, short=False).values()), 0)
        self.assertEqual(frontier(row, "K"), dict(status="TRIM", n=(5, 2, 1),
                         lo=Q(1, 2), hi=Q(3, 4), closed=False))
        self.assertEqual(feed.scores(row, (5, 2, 1))["due"], 0)
        self.assertEqual(feed.scores(row, (5, 3, 1))["due"], Q("-.00251"))
        jumps = (Q(0), Q(1, 4), Q(1, 2), Q(3, 4), Q(1))
        for t in jumps:
            n = feed.scale(row, target, t)
            worst = tuple(map(min, zip(*all_fills(row, n), strict=True)))
            self.assertEqual(tuple(feed.scores(row, n).values()), worst)
            self.assertEqual(min(worst) >= 0, t < Q(3, 4))

    def test_joint_jump_cannot_split(self):
        row = sample(due=".93498")
        self.assertEqual(frontier(row, "K"), dict(status="TRIM", n=(5, 1, 0),
                         lo=Q(1, 4), hi=Q(1, 2), closed=False))
        self.assertEqual(feed.scores(row, (5, 2, 0))["due"], 0)
        self.assertLess(feed.scores(row, (5, 2, 1))["due"], 0)

    def test_issuer_mixed_fills_at_zero(self):
        row = sample((10, 2), (9, 1), due=".75")
        scores = list(all_fills(row, (9, 1)))
        self.assertEqual(scores[-1][3], 0)
        self.assertEqual(min(x[3] for x in scores), Q("-.000001"))
        self.assertEqual(frontier(row, "K"), dict(status="STOP", n=None, lo=None,
                                                   hi=None, closed=None))

    def test_keep_and_no_buys(self):
        row = sample(due=".75")
        self.assertEqual(frontier(row, "K"), dict(status="KEEP", n=(5, 4, 2),
                         lo=Q(1), hi=Q(1), closed=True))
        row = sample(n=(5, 0, 0))
        self.assertEqual(frontier(row, "K"), dict(status="KEEP", n=(5, 0, 0),
                         lo=Q(0), hi=Q(1), closed=True))

    def test_trim_all_buys_and_stop(self):
        row = sample((1, 0), (0, 1), due=".75")
        row["e"] = Q(".99")
        self.assertEqual(frontier(row, "K"), dict(status="TRIM", n=(0, 0),
                         lo=Q(0), hi=Q(1), closed=False))
        row["remaining"] = Q(".99")
        self.assertEqual(frontier(row, "K"), dict(status="STOP", n=None, lo=None,
                                                   hi=None, closed=None))

    def test_close_distinct_jumps(self):
        b = 2**55 + 1
        z = Q(1, 20 * b)
        due = 1 - Q("1.252") * (b - 2) * z
        row = sample((0, 0), (b, b - 1), due=due, z=(z, z))
        self.assertEqual(frontier(row, "K"), dict(status="TRIM", n=(b - 2, b - 2),
                         lo=Q(b - 2, b - 1), hi=Q(b - 1, b), closed=False))

    def test_rescue_counts(self):
        keep = sample(due=".75")
        no_buys = sample((1, 0), (0, 1), due=".75")
        no_buys["e"] = Q(".99")
        stop = sample((10, 2), (9, 1), due=".75")
        group = [inspect(row, "K") for row in (keep, sample(), no_buys, stop)]
        totals = cases("TEST", "K", "FULL", group)
        self.assertEqual((totals["keep"], totals["trim"], totals["stop"]), (1, 2, 1))
        self.assertEqual((totals["trim_buy"], totals["trim_no_buy"]), (1, 1))
        self.assertEqual((totals["trim_after_short"], totals["admitted"]), (1, 3))

    def test_partial_and_absent(self):
        row = sample(n=(5, 4, 0), z=(Q(".01"), Q(".01"), None), status="PARTIAL")
        self.assertEqual(frontier(row, "K"), dict(status="TRIM", n=(5, 3, 0),
                         lo=Q(3, 4), hi=Q(1), closed=False))
        for status in ("INACTIVE", "UNKNOWN", "STOP"):
            self.assertIsNone(frontier({"plans": {"J": {"status": status, "n": None}}}, "J"))


if __name__ == "__main__":
    unittest.main()
