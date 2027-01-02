"""Критические границы сборки"""

import unittest, sys
from pathlib import Path
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r212.acceptance import joint as j


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = j.feed.cases()[0]
        cls.parts = [
            f()["cases"][cls.c["id"]]["levels"]["10"]
            for f in (j.assess, j.threshold, j.balances, j.limits, j.pricing)
        ]

    def test_primary(self):
        r = j.combine(self.c, 10, self.parts)
        self.assertEqual(
            (r["growth"], r["turnover"], r["drawdown"]), ("BELOW", "PASS", "PASS")
        )
        self.assertTrue(
            D(9341)
            < D(r["difference_usd_low"])
            <= D(r["difference_usd_high"])
            < D(9382)
        )
        self.assertEqual(r["statistical"], "UNKNOWN")

    def test_mix(self):
        a, b, *tail = self.parts
        with self.assertRaisesRegex(ValueError, "статистики"):
            j.combine(self.c, 10, [a, dict(b, statistical="PRACTICALLY_EQUAL"), *tail])
        with self.assertRaisesRegex(ValueError, "несовместимые"):
            j.combine(self.c, 10, [dict(a, left_nav=dict(low="1", high="1")), b, *tail])

    def test_threshold(self):
        self.assertEqual(j.point(D("-1"), D(0)), "NONPOSITIVE")
        self.assertEqual(j.point(j.feed.DELTA, j.feed.DELTA + 1), "AT_LEAST")
        self.assertEqual(j.point(D("1"), j.feed.DELTA), "UNKNOWN")
        self.assertEqual(j.point(D("0"), D("0.1")), "UNKNOWN")
        with self.assertRaises(ValueError):
            j.app.select([dict(period="FLAT", pair="H-M", fee_bp=10)], "H-M", 10, False)


if __name__ == "__main__":
    unittest.main()
