"""Синтетические проверки раскрытия событий и границ календаря."""

from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare as p


class Cases(unittest.TestCase):
    def test_calendar(self):
        rows = [
            dict(
                status="OK",
                full="2",
                signal=f"{1971 + (t + 11) // 12}-{(t + 11) % 12 + 1:02}-01",
            )
            for t in range(600)
        ]
        pairs = [
            dict(
                signal=a["signal"],
                next_signal=b["signal"],
                full_no_positive="1",
                full_kept="1",
                full_exit_positive="0",
            )
            for a, b in zip(rows, rows[1:])
        ]
        rows[59]["status"] = "UNKNOWN"
        projected = list(p.projection(rows, pairs))
        self.assertEqual([x["k"] for x in projected[57:61]], ["1", "", "", "1"])
        self.assertEqual(projected[599]["k"], "")
        pairs[100]["full_exit_positive"] = "1"
        with self.assertRaises(ValueError):
            list(p.projection(rows, pairs))

    def test_event(self):
        ev = dict(num=2, den=1, cash=400, complete=1)
        self.assertEqual(p.value(10000, 5500, ev), Fraction(14, 100))
        self.assertIsNone(p.value(10000, 5500, dict(ev, complete=0)))
        self.assertIsNone(p.value(10000, "", ev))

    def test_exit(self):
        self.assertEqual(p.value(10000, "", dict(num=0, den=1, cash=0, complete=1)), -1)
        self.assertIsNone(p.value(10000, "", None))

    def test_revision(self):
        old = dict(month=3, published=4, rev=1)
        new = dict(month=3, published=6, rev=2)
        self.assertIsNone(p.latest([new, old], 3))
        self.assertEqual(p.latest([new, old], 5), old)
        self.assertEqual(p.latest([new, old], 6), new)

    def test_negative_quote(self):
        for v in ("", -400, 0):
            self.assertEqual(p.positive(dict(price=v)), "")
        self.assertEqual(p.positive(dict(price=1)), 1)

    def test_uniqueness(self):
        rows = list(p.tape())
        self.assertEqual(
            len(rows), len({(r["kind"], r["month"], r["key"], r["rev"]) for r in rows})
        )
        self.assertTrue(all(0 <= r["month"] <= r["published"] < 600 for r in rows))
