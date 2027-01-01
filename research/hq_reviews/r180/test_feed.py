import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r180 import feed


class TestInputs(unittest.TestCase):
    def test_calendar(self):
        for pair in feed.cases():
            self.assertEqual(len(pair.m.daily), 503)
            self.assertEqual(len(pair.m.schedule), 24)
            self.assertEqual(pair.h.schedule, pair.m.schedule)
            self.assertEqual(pair.m.schedule[0][0], "2017-04-03")
            self.assertEqual(pair.m.schedule[-1][-1], feed.END)
        self.assertIs(feed.pair("M1").h, feed.pair("M10").h)

    def test_boundary(self):
        with self.assertRaises(ValueError):
            feed.book("B")
        end = feed.book("H").end
        self.assertNotEqual(end.nav, end.cash)
        self.assertEqual(end.nav, end.cash + end.rights + end.sales)
        row = dict(
            date=feed.END,
            settled_cash_usd="1",
            unsettled_sales_usd="2",
            dividend_receivables_usd="3",
            marked_positions_usd="4",
            nav_usd="9",
        )
        with self.assertRaises(ValueError):
            feed._balance(row)


if __name__ == "__main__":
    unittest.main()
