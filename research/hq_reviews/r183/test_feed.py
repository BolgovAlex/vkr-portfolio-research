"""Границы версии данных США"""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r183 import feed


class History(unittest.TestCase):
    def test_calendar(self):
        rows = feed.cases()
        self.assertEqual(len(rows), 300)
        self.assertEqual(sum(r["signal"]["members"] for r in rows), 150401)
        self.assertEqual(sum(r["signal"]["ready"] for r in rows), 235)
        self.assertEqual(sum(r["after"]["strict_out"] for r in rows), 270)
        self.assertEqual(sum(r["after"]["missing"] for r in rows), 17877)
        self.assertEqual(sum(r["after"]["missing_exit"] for r in rows), 568)

    def test_no_outcome_on_signal(self):
        with patch.object(feed, "_load", wraps=feed._load) as read:
            s = feed.signals()
        read.assert_called_once_with("signals.csv", feed.SIGNAL)
        self.assertFalse(
            {"end", "exits", "missing", "strict_out", "priced"} & set(s[0])
        )

    def test_turnover_dates(self):
        rows = feed.cases()
        self.assertEqual(
            (
                rows[0]["signal"]["exited"],
                rows[0]["after"]["exits"],
                rows[0]["after"]["missing_exit"],
            ),
            (3, 5, 5),
        )
        self.assertEqual(
            (rows[-1]["after"]["end"], rows[-1]["after"]["exits"]), ("2021-12-31", 4)
        )
        s = feed.signals()
        a = [r["after"] for r in rows]
        a[0]["exits"] = 6
        with (
            patch.object(feed, "_load", side_effect=[s, a]),
            self.assertRaises(ValueError),
        ):
            feed.cases()


if __name__ == "__main__":
    unittest.main()
