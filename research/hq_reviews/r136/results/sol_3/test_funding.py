"""Проверки денежной границы и нижней оценки"""

import unittest

from api import deficit_bounds, funding


class FundingTests(unittest.TestCase):
    def test_net_sale_at_broker_cash_boundary(self):
        def quote(buy, exit_weight=0.25, previous=0.625, remaining=0.375):
            return funding(dict(c=(previous, 0.0), e=exit_weight, t=0.125,
                                weights={"full": (remaining, buy)}), "full")

        # Двоичные доли позволяют получить равенство без машинной поправки
        edge = quote(0.5)
        self.assertEqual(edge, dict(buys=0.5, sales=0.5, cash_before=0.125,
                                    cash_after=0.0, gap=0.4375, required=1.0))
        harder = quote(0.5 + 2 ** -15)
        self.assertGreater(harder["gap"], edge["gap"])
        self.assertLess(harder["cash_after"], 0.0)
        self.assertIsNone(harder["required"])

        # При исходных деньгах 0,25 нужна лишь часть чистой выручки 0,4375
        inside = quote(0.5, previous=0.5, remaining=0.25)
        self.assertAlmostEqual(inside["required"], 5 / 7)
        for buy, expected in ((0.25, 0.0), (0.5, None)):
            with self.subTest(buy=buy):
                no_sale = quote(buy, exit_weight=0.0, previous=0.5, remaining=0.5)
                self.assertEqual(no_sale["sales"], 0.0)
                self.assertEqual(no_sale["required"], expected)

    def test_common_cap_attainment_and_universal_bound(self):
        current = (0.1,) * 7 + (0.0,) * 4
        z = (0.07,) * 11
        y = (0.099,) * 7 + (0.01925,) * 4
        signal = dict(c=current, e=0.25, t=0.001, z=z, u=0.099,
                      weights={"full": z, "floor": y})
        bounds = deficit_bounds(signal)
        self.assertGreater(bounds["universal"], 0.0)
        self.assertAlmostEqual(bounds["common_cap"], funding(signal, "floor")["gap"])
        self.assertLessEqual(bounds["universal"], bounds["common_cap"])
        self.assertGreater(funding(signal, "full")["gap"], bounds["common_cap"])


if __name__ == "__main__":
    unittest.main()
