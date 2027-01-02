"""Авторские проверки минимальности и границ резерва"""

from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r210 import feed
from r210.results.sol_1.api import release


class TestRelease(unittest.TestCase):
    def test_primary_minimum_and_witness(self):
        c = next(c for c in feed.packets() if c["id"] == "B/2020-11-30")
        r = release(c, 10)
        unit = 10_003
        max_one = max(buy["limit"] * unit for buy in c["buys"].values() if buy["sent"])
        self.assertEqual((r["status"], r["minimum"], r["deficit"]), ("CUT", 2, 424_978_762))
        self.assertEqual((r["max_one"], max_one), (228_378_493, 228_378_493))
        self.assertGreater(r["deficit"], max_one)
        self.assertEqual(sum(r["quantities"].values()), 2)
        for key, n in r["quantities"].items():
            self.assertTrue(0 < n <= c["buys"][key]["sent"])
        released = sum(c["buys"][key]["limit"] * unit * n for key, n in r["quantities"].items())
        self.assertEqual((r["released"], released), (456_756_986, 456_756_986))
        self.assertEqual(r["remaining"], released - r["deficit"])
        self.assertEqual(release(c, 5)["minimum"], 1)

    def test_whole_share_capacity_and_exact_coverage(self):
        orders = {"TEST.A": dict(limit=100, sent=1), "TEST.B": dict(limit=90, sent=2)}
        by_limit = 10_003
        reserve = 280 * by_limit
        exact = 190 * by_limit
        c = dict(buys=orders, reserve=reserve, stress={"10": {
            "deficit": exact, "remaining": -exact, "pending": 999_000_000,
        }})
        r = release(c, 10)
        self.assertEqual((r["status"], r["minimum"], r["remaining"]), ("CUT", 2, 0))
        self.assertEqual(r["quantities"], {"TEST.A": 1, "TEST.B": 1})

        deficit = reserve + 1
        c["stress"]["10"].update(deficit=deficit, remaining=-deficit)
        r = release(c, 10)
        self.assertEqual((r["status"], r["minimum"], r["released"], r["remaining"]),
                         ("INSUFFICIENT", None, reserve, -1))
        self.assertEqual(r["quantities"], {"TEST.A": 1, "TEST.B": 2})
        empty = release(dict(c, buys={}, reserve=0), 10)
        self.assertEqual((empty["status"], empty["max_one"], empty["released"], empty["remaining"]),
                         ("INSUFFICIENT", None, 0, -deficit))
        self.assertEqual(release(dict(c, buys=None, reserve=None), 10)["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
