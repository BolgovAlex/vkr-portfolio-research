from pathlib import Path
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r208 import feed


class TestDays(unittest.TestCase):
    def test_calendar(self):
        pairs = list(feed.matched("B-H"))
        self.assertEqual(len(pairs), 252)
        self.assertEqual(
            (pairs[111][0]["date"], pairs[112][0]["date"]), ("2020-06-11", "2020-06-12")
        )
        self.assertEqual(sum(r["execution_day"] for r, _ in pairs), 12)
        self.assertEqual(pairs[-1][0]["nav"] - pairs[-1][1]["nav"], 3833103344)

    def test_ledger(self):
        days = list(feed.cases())
        orders = [x for c in days for x in c["assets"].values() if x["sent"]]
        self.assertEqual((len(orders), sum(x["q"] != 0 for x in orders)), (431, 409))
        self.assertTrue(
            all(x["p"] is None and x["fee"] == 0 for x in orders if not x["q"])
        )
        self.assertTrue(
            any(x["q"] < 0 and not x["l"] and x["v"] is None for x in orders)
        )
        self.assertTrue(
            any(
                x["paid"] and not x["l"] and x["m"] is None
                for c in days
                for x in c["assets"].values()
            )
        )
        self.assertTrue(
            any(e["amount_micro"] == 0 for c in days for e in c["accruals"])
        )


if __name__ == "__main__":
    unittest.main()
