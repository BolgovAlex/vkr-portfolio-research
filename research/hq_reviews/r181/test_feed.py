"""Проверка календаря и границы времени"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r181 import feed


class Calendar(unittest.TestCase):
    def test_decision_isolated(self):
        read = feed._records

        def before(name):
            self.assertIn(name, (feed.ADMISSION, feed.SIGNALS))
            rows = read(name)
            if name == feed.ADMISSION:
                for r in rows:
                    del r["end"]
            return rows

        with patch.object(feed, "_records", before):
            s = feed.signals()
        self.assertEqual(len(s), 300)
        self.assertEqual(sum(r["ready"] for r in s), 235)
        self.assertTrue(all(not {"end", "after", "nominal"} & r.keys() for r in s))
        self.assertEqual(s, [r["signal"] for r in feed.cases()])

    def test_scope_and_phase(self):
        rows = feed.cases()
        days = [r for r in rows if r["nominal"]]
        self.assertEqual((len(days), days[0]["day"]), (137, "2010-07-30"))
        self.assertEqual(
            sum(
                x["prior"] == "FLAT"
                for r in days
                for x in r["signal"]["books"].values()
            ),
            116,
        )
        self.assertEqual(
            sum(x["phase"] == "STRICT" for r in rows for x in r["after"].values()), 1080
        )
        self.assertIsNone(rows[0]["after"]["H"]["lots"])
        self.assertIsNone(rows[-1]["after"]["E"]["rights"]["shared_records"])
        self.assertIsNone(rows[-1]["after"]["E"]["lots"]["common_session"])
        self.assertEqual(rows[-1]["after"]["E"]["rights"]["shared_censored"], 1)

    def test_duplicate(self):
        read = feed._records

        def duplicate(name):
            rows = read(name)
            if name == feed.LOTS:
                rows[1] = rows[0]
            return rows

        with patch.object(feed, "_records", duplicate), self.assertRaises(ValueError):
            feed.cases()

    def test_empty_gap_and_tie(self):
        rows = feed.cases()
        self.assertEqual(feed.profile(rows, [])["longest"], 0)
        v = feed.profile(rows, [r["day"] for r in rows[:12] + rows[13:25]])
        self.assertEqual(
            (v["years"], v["longest"], v["start"], v["finish"]),
            ([1997], 12, "1996-12-31", "1997-12-31"),
        )


if __name__ == "__main__":
    unittest.main()
