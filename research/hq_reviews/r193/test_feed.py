from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r193 import feed, prepare


class Shared(unittest.TestCase):
    def test_calendar(self):
        data = feed.books()
        for b in data.values():
            self.assertEqual(len(b["nav"]), 503)
            periods = feed.intervals(b)
            self.assertEqual(len(periods), 24)
            self.assertEqual(periods, feed.intervals(data["H"]))
            self.assertEqual(
                (periods[0][0], periods[-1][1]), ("2017-04-03", "2019-04-01")
            )
            self.assertEqual(
                sum(b["end"][k] for k in ("cash", "sales", "rights", "equity")),
                b["nav"]["2019-04-01"],
            )
        self.assertEqual(
            data["H"]["nav"]["2019-04-01"] - data["M1"]["nav"]["2019-04-01"],
            D("-51.17722"),
        )

    def test_fills(self):
        rows = [s for b in feed.books().values() for s in b["signals"]]
        self.assertEqual(sum(len(s["orders"]) for s in rows), 688)
        self.assertEqual(sum(len(s["fills"]) for s in rows), 650)
        self.assertTrue(
            any(
                "CUSIP.46120E602" in s["orders"] and "CUSIP.46120E602" not in s["fills"]
                for s in rows
            )
        )

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            prepare.orders([["X", "1", "12.34"], ["X", "1", "12.34"]])


if __name__ == "__main__":
    unittest.main()
