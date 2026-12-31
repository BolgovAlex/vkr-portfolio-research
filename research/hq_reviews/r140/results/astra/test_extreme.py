"""Вымышленные пакеты, полный перебор только коротких учебных исполнений"""

import sys
import unittest
from fractions import Fraction as F
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r140 import feed
from r140.results.astra.api import extreme
from r140.results.astra.run import classify


def enumerate_fills(t, remaining):
    s = t["state"]
    ranges: list = [range(n + 1) for n in remaining]
    ranges.extend(range(s["delta"][i] + 1) for i in t["buy"])
    ranges.extend((0, s["c"][i]) for i in s["held"])
    for values in product(*ranges):
        amounts = iter(values)
        done = {i: s["delta"][i] + next(amounts) for i in t["sell"]}
        done.update({i: next(amounts) for i in t["buy"]})
        frozen = {i: next(amounts) for i in s["held"]}
        pos = [frozen.get(i, F(0)) for i in range(len(s["c"]))]
        for i in s["known"]:
            pos[i] = (s["before"][i] + done.get(i, 0)) * s["prices"][i] / 100000
        b = sum(done[i] * s["prices"][i] / 100000 for i in t["buy"])
        sold = s["e"] - sum(done[i] * s["prices"][i] / 100000 for i in t["sell"])
        capital = 1 - F(2001, 1000000) * b - F(1999, 1000000) * sold
        yield (
            1 - sum(s["k"]) - s["e"] - sum(frozen.values()) - F(1002001, 1000000) * b,
            F(4, 5) * capital - sum(pos),
            min(capital / 10 - x for x in pos),
            min(s["w"][i] - pos[i] for i in t["sell"]),
        )


class TestCorners(unittest.TestCase):
    def compare_all(self, t):
        for rem in product(*(range(n + 1) for n in t["amounts"])):
            lows = tuple(map(min, zip(*enumerate_fills(t, rem))))
            for mode in feed.MODES:
                expected = min(lows if mode == "strict" else lows[:3]) >= 0
                got = extreme(t, rem, mode)
                self.assertEqual(got["passed"], expected)
                self.assertEqual(expected, feed.permit(t, rem, mode))
                for key, low in zip(("cash", "total", "single", "goal"), lows, strict=True):
                    self.assertIsInstance(got[key], F)
                    self.assertEqual(got[key], low)

    def test_one_seller_is_worse_than_both(self):
        c = ("0.09998", "0.09998", 0)
        t = feed.prepare(feed.previous.candidate(c, 0, (*c[:2], "0.05"), (1, 9998, 2500)))
        self.assertEqual(t["amounts"], (3, 1))
        # Пока не прошла ни одна продажа, даже после всех покупок 10% соблюдены
        self.assertGreater((1 - F(2001, 1000000) / 20) / 10, F("0.09998"))
        self.assertLess(extreme(t, (3, 1), "strict")["single"], 0)
        self.assertTrue(extreme(t, (2, 1), "strict")["passed"])
        phases, _ = classify(t)
        self.assertTrue(phases["strict_partial"] and not phases["goal_changes_any"])
        self.compare_all(t)

    def test_frozen_exactly_at_cap_and_goal_still_reported(self):
        s = feed.previous.candidate(("0.099992002", "0.01", 0), "0.02",
                                    ("0.099992002", 0, "0.01"), (None, 500, 250))
        t = feed.prepare(s)
        risk = extreme(t, (1,), "risk")
        self.assertEqual(risk["single"], 0)
        self.assertEqual(risk["goal"], F(-1, 200))
        self.assertTrue(risk["passed"])
        self.assertFalse(extreme(t, (1,), "strict")["passed"])
        phases, _ = classify(t)
        self.assertTrue(phases["strict_full"] and phases["risk_now"])
        self.assertTrue(phases["goal_changes_any"] and phases["goal_alone_wait"])
        self.compare_all(t)
        for rem in ((True,), (-1,), (3,), ()):
            with self.assertRaises(ValueError):
                extreme(t, rem, "strict")

    def test_two_residuals_jointly_exceed_equity(self):
        t = feed.prepare(feed.previous.candidate(
            ("0.08",) * 9 + (0,), 0, ("0.07",) * 2 + ("0.08",) * 7 + ("0.085",),
            (1000,) * 9 + (8500,)))
        for rem in ((0, 1), (1, 0)):
            self.assertTrue(extreme(t, rem, "risk")["passed"])
        self.assertLess(extreme(t, (1, 1), "risk")["total"], 0)
        self.compare_all(t)
