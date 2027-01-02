"""Проверки денежного решения и разделения сценариев"""

import sys, unittest
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r213.acceptance import joint as j
from r213.results.astra.api import frontier
from r213.results.sol_1.api import limits
from r213.results.sol_2.api import statement
from r213.results.sol_3.api import availability
from r213.results.sol_4.api import execution


class Joint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = j.feed.cases()[0]
        cls.parts = [
            f(cls.c)["levels"]["10"]["0"]
            for f in (frontier, limits, statement, availability, execution)
        ]
        cls.r = j.combine(cls.c, 10, 0, cls.parts)

    def test_primary(self):
        r = self.r
        self.assertEqual(r["position"], "BETWEEN")
        self.assertEqual(r["settlement_date"], "UNKNOWN")
        self.assertTrue(
            D(9333)
            < D(r["difference_usd"]["low"])
            < D(r["difference_usd"]["high"])
            < D(9374)
        )
        with self.assertRaises(ValueError):
            j.app.choose([r], "H-M", 10, 0, True, 0, 80)

    def test_cash(self):
        for side in ("left", "right"):
            leg = self.r[side]
            self.assertEqual(
                j.app.available(leg, 10, 0, "75.2341", 80)["status"], "PENDING"
            )
            self.assertEqual(
                j.app.available(leg, 10, 0, "75.2342", 80)["status"], "AVAILABLE"
            )
            self.assertEqual(
                j.app.available(leg, 10, 0, 100, 100)["status"], "IMPOSSIBLE"
            )
            self.assertEqual(
                j.app.available(leg, 0, 0, 100, 100)["status"], "AVAILABLE"
            )
            with self.assertRaises(ValueError):
                j.app.available(leg, 10, 0, "100.0001", 80)

    def test_sale_is_receivable(self):
        a, s, t, u, w = self.parts
        broken = dict(u, left=dict(u["left"], cash_usd=t["left"]["after_usd"]))
        with self.assertRaisesRegex(ValueError, "границы"):
            j.combine(self.c, 10, 0, [a, s, t, broken, w])


if __name__ == "__main__":
    unittest.main()
