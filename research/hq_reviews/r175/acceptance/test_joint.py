"""Опасные границы общей сборки"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from app import feed, replay, post, nav, measure, submit, render


class TestAccount(unittest.TestCase):
    def test_information(self):
        for k in (0, 40, 80):
            a, b = replay(k, True, 0), replay(k, False, 100)
            self.assertEqual(
                [r for r in a if r["month"] < 2], [r for r in b if r["month"] < 2]
            )
            self.assertEqual(
                [r for r in a if r["month"] < 2][-1]["state"]["fees"],
                (240 + k) * 100000,
            )
            self.assertIn("К получению", render(b))

    def test_credit(self):
        trail = replay(0, False, 0)
        self.assertEqual(
            next(r for r in trail if r["label"] == "ex_div_I")["state"]["due"],
            {"div_I": 0},
        )
        last = trail[-1]["state"]
        for key in ("sale_A", "div_A", "div_I"):
            with self.assertRaises(ValueError):
                post(last, feed.pay(key))

    def test_price(self):
        close = replay(80, False, 0)[-1]
        marks = close["prices"].copy()
        del marks["I"]
        with self.assertRaises(ValueError):
            nav(close["state"], marks)
        with self.assertRaises(ValueError):
            measure(close["state"], marks, feed.laws())

    def test_buying_power(self):
        trail = replay(40, False, 0)
        s = next(r for r in trail if r["label"] == "buy_L")["state"]
        order = feed.order("M", 79, 10000)
        self.assertEqual(submit(s, order), 78)
        self.assertEqual(s["due"]["div_A"], 100 * feed.UNIT)
        s["cash"] = 79 * 100100000
        self.assertEqual(submit(s, order), 79)
        s["cash"] -= 1
        self.assertEqual(submit(s, order), 78)


if __name__ == "__main__":
    unittest.main()
