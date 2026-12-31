import sys
import unittest
from collections import Counter
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.resolve()))
import joint as j


class Cross(unittest.TestCase):
    def test_budget(self):
        parts = j.decompose(
            {"a": F(1, 10), "b": F(1, 10), "c": 0},
            {
                "a": {"quantity": 3, "residual": 1000, "price": 3000},
                "b": {"quantity": None, "residual": None, "price": None},
                "c": {"quantity": 0, "residual": 0, "price": None},
            },
        )
        self.assertEqual(parts["whole"], F(9, 100))
        self.assertEqual(parts["unknown"], F(1, 10))
        self.assertEqual(parts["rounding"], F(1, 100))
        self.assertEqual(parts["missing"], 1)

    def test_units(self):
        totals = Counter(
            late_dates=1,
            late_equity=F(4, 5),
            whole=F(1, 2),
            rounding=F(1, 10),
            unknown=F(1, 5),
            claim_unknown=1,
        )
        j.validate_total(totals)
        totals["unknown"] += 1
        with self.assertRaises(ValueError):
            j.validate_total(totals)

    def test_exact_lot(self):
        parts = j.decompose(
            {"x": F(1, 10)}, {"x": {"quantity": 1, "residual": 0, "price": 10000}}
        )
        self.assertEqual(parts["rounding"], 0)
        with self.assertRaises(ValueError):
            j.decompose(
                {"x": F(1, 10)},
                {"x": {"quantity": 0, "residual": 10000, "price": 10000}},
            )

    def test_unknown_not_zero(self):
        with self.assertRaises(ValueError):
            j.decompose(
                {"x": F(1, 10)}, {"x": {"quantity": 0, "residual": None, "price": None}}
            )

    def test_cutoff(self):
        x = {
            "day": "2019-12-27",
            "first_session": None,
            "payable_on": None,
            "reason": "UNKNOWN",
            "spendable": "UNKNOWN",
        }
        end = "2019-12-31"
        self.assertEqual(j.timing(x, end), "unknown")
        self.assertEqual(
            j.timing({**x, "reason": "PAYMENT_OUTSIDE_WINDOW"}, end), "pending"
        )
        self.assertEqual(j.timing({**x, "first_session": end}, end), "elapsed")
        self.assertEqual(j.timing({**x, "day": "2020-01-02"}, end), "shared")
        with self.assertRaises(ValueError):
            j.timing({**x, "spendable": True}, end)

    def test_missing_session(self):
        cal = j.SessionCalendar(["2021-12-29", "2021-12-30", "2021-12-31"])
        frame = {
            "start": cal.days[0],
            "day": cal.days[2],
            "span": [cal.days[0], cal.days[2]],
        }
        with self.assertRaises(ValueError):
            j.claims(frame, None, cal, {d: i for i, d in enumerate(cal.days)})

    def test_calendar_on_additions(self):
        extra = Counter()
        records = {
            "A": Counter(pending=1, shared=2),
            "B": Counter(unknown=3),
            "C": Counter(),
        }
        j.add_intersection(extra, records, "A")
        j.add_intersection(extra, records, "C")
        self.assertEqual(extra["paths"], 2)
        self.assertEqual(extra["with_record"], 1)
        self.assertEqual(extra["claim_pending"], 1)
        self.assertEqual(extra["claim_unknown"], 0)
        self.assertEqual(extra["claim_shared"], 2)
        with self.assertRaises(ValueError):
            j.add_intersection(extra, records, "D")
