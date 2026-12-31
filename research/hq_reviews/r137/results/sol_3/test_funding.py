"""Опасные края расчета до покупки"""

import unittest

from api import funding, required


class FundingTests(unittest.TestCase):
    def test_net_sale_threshold_at_fixed_exposure(self):
        delay_buy = 0.02 / 1.002001
        delayed = dict(B=delay_buy, S=0.90, F=0.08 + delay_buy)
        available = dict(B=0.08, S=0.90, F=0.16)
        switched = dict(B=0.12, S=0.94, F=0.16)
        s = dict(c=(0.08, 0.0, 0.0), e=0.90, plans={
            ("robust", "delayed"): {"retain": delayed},
            ("robust", "available"): {"retain": available},
            ("full", "available"): {"retain": switched},
        })
        z = funding(s, "robust", "delayed", "retain")
        self.assertAlmostEqual(z["before"], 0.02, places=14)
        self.assertAlmostEqual(z["paid"], 0.02, places=14)
        self.assertAlmostEqual(z["free"], 0.0, places=14)
        self.assertAlmostEqual(z["pending"], 0.90 * 0.998001, places=14)
        self.assertAlmostEqual(z["total"], z["pending"], places=14)
        today = funding(s, "robust", "available", "retain")
        self.assertEqual(today["pending"], 0.0)
        self.assertEqual(today["free"], today["total"])

        q = required(s, "robust")
        self.assertAlmostEqual(q, (1.002001 * 0.08 - 0.02) / (0.998001 * 0.90), places=14)
        self.assertLess(q, required(s, "full"))
        self.assertAlmostEqual(today["before"] + q * z["pending"], today["paid"], places=14)
        self.assertLess(today["before"] + (q - 1e-6) * z["pending"], today["paid"])

    def test_zero_and_impossible_without_sales(self):
        s = dict(c=(), e=0.0, plans={("robust", "available"): {"retain": dict(B=0.0, S=0.0)}})
        self.assertEqual(required(s, "robust"), 0.0)
        s["plans"]["robust", "available"]["retain"]["B"] = 1.0
        self.assertIsNone(required(s, "robust"))


if __name__ == "__main__":
    unittest.main()
