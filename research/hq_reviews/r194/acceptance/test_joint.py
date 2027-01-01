from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


class Joint(unittest.TestCase):
    def test_calendar_and_sensitivity(self):
        data = j.assemble()
        h = data["summary"][0]
        self.assertEqual(
            (h["pair"], h["positive"], h["inside"], h["n_from_sign"], h["disjoint"]),
            ("H-M", 15, 12, 36, 1),
        )
        rows = [r for r in data["overlap"] if r["pair"] == "H-M"]
        self.assertEqual([int(r["year"]) for r in rows], list(range(2004, 2012)))
        self.assertEqual(
            [(r["year"], r["reversed"]) for r in rows if r["reversed"]],
            [("2009", 3), ("2011", 3)],
        )
        self.assertTrue(
            all(
                r["n"] == r["kept"] + r["reversed"] + r["tied"] for r in data["overlap"]
            )
        )
        self.assertEqual(
            sum(r["n"] for r in data["lengths"] if r["pair"] == "H-M"), 253
        )

    def test_shared_time(self):
        base = j.feed.books()["M"]
        grow = [
            j.feed.Mark(m.date, m.months, m.ready, F(2**i), m.fees)
            for i, m in enumerate(base)
        ]
        flat = [j.feed.Mark(m.date, m.months, m.ready, F(1), m.fees) for m in base]
        self.assertEqual(j.residuals("X-Y", grow, flat, 1, 11), [])
        flipped = j.residuals("Y-X", flat, grow, -1, 12)
        self.assertEqual(
            [(row["year"], row["kept"]) for row in flipped],
            [("2007", 66), ("2008", 66)],
        )
        with self.assertRaises(ValueError):
            j.residuals("X-Y", grow, flat, -1, 12)

    def test_distinct_criteria(self):
        data = j.assemble()
        rows = [r for r in data["regret"] if r["grid"] == "from" and r["years"] == "1"]
        self.assertEqual(
            [(r["book"], r["solo"], r["selected"]) for r in rows],
            [("H", 92, True), ("B", 102, False), ("M", 46, False), ("E", 3, False)],
        )
        self.assertEqual(sum(r["solo"] for r in rows) + 10, 253)
        june = next(r for r in data["timing"] if r["pair"] == "B-M" and r["n"] == 23)
        self.assertTrue(j.D(june["single"]) < 0 < j.D(june["equal"]))


if __name__ == "__main__":
    unittest.main()
