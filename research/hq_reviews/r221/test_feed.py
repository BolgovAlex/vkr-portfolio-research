"""Проверки общего календаря и границ неизвестности"""

import csv
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r221 import feed


class Calendar(unittest.TestCase):
    def setUp(self):
        tables = []
        for path in feed.INPUTS:
            with (feed.ROOT / path).open(encoding="utf-8", newline="") as stream:
                tables.append(list(csv.DictReader(stream)))
        self.years, self.accounts = tables

    def test_scopes(self):
        a, b = feed.cases()
        self.assertEqual((a["months"], b["months"]), (264, 300))
        for k in feed.BOOKS:
            self.assertEqual(a["books"][k], b["books"][k][:22])
            inherited = b["books"][k][-2]
            self.assertEqual((inherited["year"], inherited["substitutions"]), (2020, 0))
            self.assertEqual(sum(r["cash"] for r in b["books"][k]), 65)
        self.assertIsNot(a["books"]["B"][0], b["books"]["B"][0])

    def test_duplicate(self):
        self.years[-1] = self.years[0]
        with self.assertRaisesRegex(ValueError, "year keys"):
            feed.build(self.years, self.accounts)

    def test_link(self):
        self.years[-1]["nav_open_usd"] = "100000"
        with self.assertRaisesRegex(ValueError, "NAV"):
            feed.build(self.years, self.accounts)

    def test_terminal(self):
        next(a for a in self.accounts if a["window"] == "FLAT")["nav_usd"] = "1"
        with self.assertRaisesRegex(ValueError, "R220"):
            feed.build(self.years, self.accounts)


if __name__ == "__main__":
    unittest.main()
