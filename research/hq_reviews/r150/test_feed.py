"""Вымышленные состояния для контроля времени, денег и целых заявок"""

from fractions import Fraction as Q
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r150 import feed


def demo():
    q = (Q(8, 100), Q(6, 100))
    src = dict(
        history=(Q(100000),),
        day="TEST",
        book="H",
        ready=True,
        c=(Q(1, 5), Q(0)),
        e=Q(0),
        due=Q(904, 1000),
        remaining=Q(3, 4),
        plans={0: {"best": {"q": q}, "simple": {"q": q}}},
    )
    return src, ((Q(100), "OK"), (Q(100), "OK"))


class TestWhole(unittest.TestCase):
    def test_partial(self):
        src, marks = demo()
        r = feed.prepare(src, (marks[0], (None, "NO_PATH")))
        p = r["plans"]["K"]
        self.assertEqual((p["status"], p["n"]), ("PARTIAL", (80, 0)))
        r = feed.prepare(src, ((None, "NO_PATH"), marks[1]))
        self.assertEqual(r["plans"]["K"]["status"], "UNKNOWN")
        self.assertIsNone(r["plans"]["K"]["n"])

    def test_missing_sale(self):
        r = feed.prepare(*demo())
        n = r["plans"]["K"]["n"]
        self.assertEqual(n, (80, 60))
        self.assertGreater(min(feed.scores(r, n, short=False).values()), 0)
        self.assertLess(feed.scores(r, n)["due"], 0)
        smaller = feed.scale(r, n, Q(59, 60))
        self.assertEqual(smaller, (80, 59))
        self.assertGreater(min(feed.scores(r, smaller).values()), 0)

    def test_receipt(self):
        src, prices = demo()
        r = feed.prepare(dict(src, e=Q(4, 5)), prices)
        n = r["plans"]["K"]["n"]
        self.assertEqual(feed.scores(r, n)["free"], -Q(60 * 1001, 10**6))
        self.assertEqual(feed.scores(r, feed.scale(r, n, Q(0)))["free"], 0)

    def test_clock(self):
        member = dict(cusip="XX", permno="1")
        prior = dict(day="2016-01-29", members={"T": member})
        now = dict(day="2016-02-29", members={"T": member})
        frame = dict(
            start=prior["day"],
            day=now["day"],
            span=[prior["day"], now["day"]],
            nominal=[dict(date="2016-03-01")],
        )
        with self.assertRaisesRegex(ValueError, "цена"):
            feed.quotes(prior, now, frame, ("T",))
        frame["nominal"] = []
        duplicate = dict(now, members={"T": member, "X": member})
        self.assertEqual(
            feed.quotes(prior, duplicate, frame, ("T",)), ((None, "IDENTITY"),)
        )

    def test_basis(self):
        anchor = "2016-01-29"
        days = ["2016-02-01", "2016-02-02"]
        r = dict(
            anchor=anchor,
            security_id="XX",
            price=20,
            quote="conditional_nominal_vendor_close",
            date=days[0],
        )
        entry = dict(r, kind="entry", event=None)
        start = dict(r, kind="path", basis_failure=False, cash_failure=False, factor=1)
        end = dict(start, date=days[1], price=25)
        self.assertEqual(
            feed.quote([entry, start, end], anchor, "XX", days), (25, "OK")
        )
        for bad in (dict(start, basis_failure=True), dict(start, factor=2)):
            self.assertIsNone(feed.quote([entry, bad, end], anchor, "XX", days)[0])


if __name__ == "__main__":
    unittest.main()
