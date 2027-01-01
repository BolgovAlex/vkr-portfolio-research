from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r190 import feed


class TestFeed(unittest.TestCase):
    def test_calendar(self):
        rows = feed.months()
        self.assertEqual(len(rows), 300)
        self.assertEqual(
            (rows[269]["end"], rows[270]["day"], rows[270]["end"]),
            ("2019-06-28", "2019-06-28", "2019-07-31"),
        )
        self.assertEqual(sum(r["ready"] and r["strict"] for r in rows), 205)
        self.assertEqual(sum(any(r[b] for b in feed.BOOKS) for r in rows), 5)
        for b, pair in feed.accounts().items():
            self.assertEqual(sum(m[b] for m in rows), pair["FLAT"]["substitutions"])
            self.assertEqual(sum(m[b] for m in rows[:270]), 0)
            self.assertFalse(any(m[b] for m in rows if m["end"].startswith("2020")))
        self.assertFalse(any(m["strict"] for m in rows[270:]))

    def test_counts(self):
        for b, r in feed.risks().items():
            ps = [p for p in feed.phases() if p["book"] == b]
            self.assertEqual(len(ps), 12)
            self.assertEqual(sum(p["windows"] for p in ps), 259)
            self.assertEqual(sum(p["above_25"] for p in ps), r["above_25"])
            self.assertLessEqual(r["above_25"], r["drawdowns"])


if __name__ == "__main__":
    unittest.main()
