import csv
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


class TestAnnual(unittest.TestCase):
    def test_scales_and_missing(self):
        for v, mass in (("R19", Fraction(1)), ("R77", Fraction(4, 9))):
            data = feed.books(v)
            for b in feed.BOOKS:
                self.assertEqual(
                    sum(r["weight"] for r in data[b] if r["nav_usd"] is not None),
                    0 if b == "M" else mass,
                )
        self.assertEqual(feed.books("R19")["B"][2]["nav_usd"], Decimal("105192.788531"))
        self.assertEqual(feed.books("R77")["B"][2]["nav_usd"], Decimal("105196.145449"))

    def test_zero_and_duplicate(self):
        with feed.FILE.open(encoding="utf-8", newline="") as f:
            data = list(csv.DictReader(f))
        with self.assertRaises(ValueError):
            feed.parse(data + [data[0]])
        next(r for r in data if not r["nav_usd"])["nav_usd"] = "0"
        with self.assertRaises(ValueError):
            feed.parse(data)


if __name__ == "__main__":
    unittest.main()
