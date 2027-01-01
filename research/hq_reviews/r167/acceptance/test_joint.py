"""Оплата и поддержка агрегата без архива"""

import copy
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import feed, turnover
from r167.results.sol_2.app import quote, EXAMPLE


class TestHQ(unittest.TestCase):
    def test_cash(self):
        r = quote(EXAMPLE)
        self.assertEqual(r["status"], "PAID_IN_MODEL")
        self.assertEqual(r["cash_after_purchase_usd"], "0.9889")
        self.assertEqual(r["saving_posted_usd"], "0.033")
        doc = copy.deepcopy(EXAMPLE)
        doc["saved_usd"] = "17"
        r = quote(doc)
        self.assertEqual((r["status"], r["saving_posted_usd"]), ("STOP", "0"))
        self.assertNotIn("orders", r)

    def test_denominator(self):
        a = feed.book(1000, (feed.Q(".09"),), (0,), feed.Q(".18"))
        b = feed.book(1000, (0,), (feed.Q(".09"),), 0)
        row = dict(books={"H": a, "B": b}, pairs={"HB": feed.merge(a, b)})
        self.assertEqual(turnover([row] * 4), (4, None))
        self.assertEqual(turnover([row] * 5), (5, 5000))


if __name__ == "__main__":
    unittest.main()
