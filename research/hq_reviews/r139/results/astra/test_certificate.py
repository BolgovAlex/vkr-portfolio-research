"""Точные вымышленные примеры, без чтения истории"""

import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r139 import feed
from r139.results.astra.api import certificate
from r139.results.astra.run import classify


class TestCertificate(unittest.TestCase):
    def test_round_sales_before_reserving_for_buy(self):
        s: dict = feed.candidate(("0.09999", "0.06", 0), "0.02",
                           ("0.09999", "0.0555", "0.05"), (None, 100, 40))
        self.assertEqual(s["cost_cap"] * feed.V, 2500)
        self.assertEqual(feed.decide(s, "lock"), (0, -5, 62))
        self.assertFalse(certificate(s)["impossible"])

        def protected(shares):
            net = feed.V - feed.SELL * 2500 - feed.BUY * 40 * shares
            return 9999 <= feed.ONE * net

        self.assertTrue(classify(s)["cap_binds_admitted_buy"])
        self.assertTrue(protected(62))
        self.assertFalse(protected(63))
        self.assertFalse(protected(125))
        wrong = (10 - feed.SELL * 2450) / feed.BUY
        self.assertEqual(wrong // 40, 63)

    def test_negative_budget_not_impossibility(self):
        # Продажу вызывает резерв, хотя обе позиции можно оставить по 10%
        s = feed.candidate(("0.1", "0.1"), 0, ("0.1", "0.1"), (None, 100))
        self.assertEqual(s["cost_cap"], 0)
        self.assertEqual(s["delta"], (0, -1))
        self.assertIsNone(feed.decide(s, "lock"))
        flags = classify(s)
        self.assertTrue(flags["unknown"] and flags["cap_negative"])
        self.assertEqual(certificate(s), dict(upper_nav=F(1), impossible=False, reason=None))
        unchanged = dict(s, target=s["before"], delta=(0, 0))
        self.assertEqual(feed.decide(unchanged, "lock"), (0, 0))

    def test_lot_makes_sale_unavoidable(self):
        s: dict = feed.candidate(("0.099999", "0.01"), 0, ("0.099999", "0.00999"),
                           (None, 1000))
        self.assertGreater(1 - feed.SELL * F(1, 100000), 10 * s["m"])
        self.assertEqual(certificate(s), dict(upper_nav=1 - feed.SELL / 100,
                                              impossible=True, reason="FROZEN_SINGLE"))

    def test_frozen_target_and_total(self):
        smaller = feed.candidate(("0.01",), 0, (0,), (None,))
        self.assertEqual(certificate(smaller)["reason"], "FROZEN_TARGET")
        self.assertTrue(classify(smaller)["only_frozen"])
        c = ("0.08",) * 10
        total = feed.candidate(c, "0.01", c, (None,) * 10)
        self.assertEqual(certificate(total)["reason"], "FROZEN_TOTAL")
        equal = feed.candidate(c, 0, c, (None,) * 10)
        self.assertFalse(certificate(equal)["impossible"])
        self.assertEqual(feed.decide(equal, "lock"), (0,) * 10)
