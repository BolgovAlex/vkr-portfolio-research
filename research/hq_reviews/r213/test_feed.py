"""Проверки стоимости последней продажи"""

from decimal import Decimal as D
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r213 import feed as f


class Close(unittest.TestCase):
    def setUp(self):
        self.c = f.cases()[0]
        self.assertEqual(self.c["id"], "STRICT/H-M")

    def test_primary(self):
        c = self.c
        h = f.close(c, "left", 10, 0)
        self.assertGreater(h["weight"], D("0.8"))
        self.assertEqual(h["slip_usd"][1], 0)
        self.assertTrue(D(285) < h["fee_usd"][0] < h["fee_usd"][1] < D(286))
        self.assertEqual(f.close(c, "right", 0, 0)["factor"], 1)

    def test_cash_and_fee_base(self):
        c = self.c
        c["left"].update(nav3_usd="100", cash3_usd="0")
        c["levels"]["10"]["left_usd"] = dict(low="100", high="100")
        q = f.close(c, "left", 10, 100)
        self.assertEqual(q["fee_usd"], (D("0.099"),) * 2)
        self.assertEqual(q["after_usd"], (D("98.901"),) * 2)
        c["left"]["cash3_usd"] = "100"
        self.assertEqual(f.close(c, "left", 10, 100)["factor"], 1)
        c["left"]["cash3_usd"] = "100.01"
        with self.assertRaises(ValueError):
            f.close(c, "left", 10, 100)

    def test_periods(self):
        c = f.cases()
        self.assertEqual([x["months"] for x in c], [270] * 3 + [300] * 3)
        self.assertEqual([x["left"]["substitutions"] for x in c], [0, 0, 0, 4, 5, 4])
        with self.assertRaises(ValueError):
            f.close(c[0], "left", 10, -1)


if __name__ == "__main__":
    unittest.main()
