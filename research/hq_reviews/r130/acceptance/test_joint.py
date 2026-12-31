import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Assembly(unittest.TestCase):
    def test_calendar_break(self):
        rows = [
            {"end": f"{y}-{month:02}-28", "pass": (y, month) != (2020, 11)}
            for y in (2020, 2021)
            for month in range(1, 13)
        ]
        v = j.coverage(rows, "pass")
        self.assertEqual(
            (v["months"], v["longest"], v["start"], v["years"]),
            (23, 13, "2020-12-28", ["2021"]),
        )

    def test_no_result(self):
        self.assertIsNone(j.contrast({"x": 1}, {"x"}, "snapshot", {}, None))
        self.assertIsNone(j.contrast({"x": 0}, set(), "snapshot", {}, F(0)))
        self.assertIsNone(j.effects([])["abs_pp"])

    def test_cash_changes_sign(self):
        w = {"x": F(1, 10), "y": F(1, 10)}
        outcome = {
            "rows": {
                "x": {"values": {"snapshot": 0.2}},
                "y": {"values": {"snapshot": -0.1}},
            }
        }
        delta, flip = j.contrast(w, {"x"}, "snapshot", outcome, F(1, 100))
        self.assertEqual((delta, flip), (F(1, 50), True))
        self.assertEqual(j.effects([(delta, flip)] * 12)["abs_pp"], 2)
        with self.assertRaises(ValueError):
            j.contrast(w, {"x"}, "snapshot", outcome, F(0))

    def test_threshold(self):
        v = j.effects([(F(-1, 100), False)] * 11 + [(F(1, 100) + F(1, 10**18), False)])
        self.assertEqual(v["over_one_pp"], 1)
        self.assertIsNone(j.effects([(F(1, 10), True)])["abs_pp"])

    def test_anchor(self):
        signal = {"day": "2010-07-30", "members": {"a": {"cusip": "A"}}}
        path = dict(
            kind="path",
            anchor="2010-06-30",
            date="2010-08-03",
            security_id="A",
            price=2,
            quote=j.QUOTE,
            basis_failure=False,
        )
        frame = dict(
            day="2010-08-31", span=["2010-07-30", "2010-08-02"], nominal=[path]
        )
        out = {"rows": {"a": {"values": {"s02": 0}}}}

        def counts():
            return j.gap(signal, frame, out, {"a"}, {"a": {"reason": "NO_ENTRY"}})

        self.assertEqual(counts()["has_change"], 1)
        self.assertEqual(counts()["later_same_anchor"], 0)
        path["anchor"] = signal["day"]
        self.assertEqual(counts()["later_same_anchor"], 1)
        path["date"] = "2010-09-01"
        self.assertEqual(counts()["later_same_anchor"], 0)

    def test_endpoints(self):
        self.assertEqual(len(j.feed.DAYS), 300)
        self.assertEqual(len([s for s in j.feed.DAYS if s >= j.LATE]), 137)
        self.assertEqual(j.feed.CALENDAR[-1], "2021-12-31")
        self.assertEqual(j.feed.dates_for(j.feed.FIRST)[-1], "1996-11-29")
