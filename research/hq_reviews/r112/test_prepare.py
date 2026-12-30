"""Проверка протокола на вымышленных ключах."""

import sys
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame
import prepare


class Tests(unittest.TestCase):
    def test_ties(self):
        x = [0.0] * 7 + [0.01] * 53
        limits, counts, rows, spread = frame.predict([x, x])
        self.assertEqual((limits[0, 6], counts[0, 6]), (0, 7))
        self.assertEqual(
            rows[1],
            {"k": 6, "i": 0, "j": 1, "SYNC": 420, "SHIFT": 0, "SORT": 420, "IND": 49},
        )
        self.assertEqual(spread[0]["SYNC"], 0)
        self.assertAlmostEqual(spread[0]["IND"], 2 * 7 * 53 * 0.01 / 3600)

    def test_pairing(self):
        x = list(map(float, range(60)))
        _, counts, rows, spread = frame.predict([x, x[::-1]])
        self.assertEqual(counts[1, 3], 3)
        self.assertEqual(
            (rows[1]["SYNC"], rows[1]["SORT"], rows[1]["IND"]), (0, 360, 36)
        )
        self.assertEqual(spread[0]["SORT"], 0)
        self.assertEqual(spread[0]["SYNC"], 30)

    def test_shape(self):
        with self.assertRaises(ValueError):
            frame.predict([[0.0] * 59] * 2)
        with self.assertRaises(ValueError):
            frame.predict([[0.0] * 59 + [float("nan")]] * 2)

    def test_time(self):
        end = date(2021, 12, 31)
        at = datetime(2021, 12, 31, 21, tzinfo=UTC)
        check = prepare.reason
        obs = "observed_archive_proxy"
        self.assertEqual(check(obs, end, end, at), "TIME")
        self.assertEqual(check(obs, end, end, at.replace(hour=22)), "ELIGIBLE")
        self.assertEqual(check(obs, end, end, at.replace(tzinfo=None)), "TIME")
        self.assertEqual(check(obs, end, end, datetime(2022, 1, 1, tzinfo=UTC)), "TIME")
        self.assertEqual(check(obs, end, end, None), "TIME")
        self.assertEqual(check(obs, end, None, at), "END")
        self.assertEqual(check("quarantine", end, end, at), "STATUS")

    def test_shared_time(self):
        d = date(2016, 7, 29)
        at = datetime(2016, 7, 29, 20, 1, tzinfo=UTC)
        self.assertEqual(
            prepare.reason("observed_saved_snapshot_proxy", d, d, at), "ELIGIBLE"
        )
