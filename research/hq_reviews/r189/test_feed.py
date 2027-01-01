from pathlib import Path
import sys
import unittest
from decimal import Decimal as D

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r189 import feed, prepare


class TestCalendar(unittest.TestCase):
    def test_partition(self):
        paths = feed.paths()
        windows = feed.windows()
        self.assertEqual(prepare.calendar(paths), windows)
        for book, rows in paths.items():
            first, last = [feed.section(rows, windows[i]) for i in (0, 12)]
            self.assertEqual(first[:-1] + last, rows[1:], book)
            for w in windows:
                s = feed.section(rows, w)
                self.assertEqual(
                    [r["point"] for r in s if r["point"] is not None],
                    list(range(w["window"], w["window"] + 13)),
                )

    def test_start_is_not_the_first_trade(self):
        paths = feed.paths()
        with self.assertRaisesRegex(ValueError, "STOP bounds"):
            feed.section(paths["H"], dict(feed.windows()[0], lo=0))
        paths["M3"][1]["rights_usd"] += D(".01")
        with self.assertRaisesRegex(ValueError, "STOP M3"):
            prepare.calendar(paths)


if __name__ == "__main__":
    unittest.main()
