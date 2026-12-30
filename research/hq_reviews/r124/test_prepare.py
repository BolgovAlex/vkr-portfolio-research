"""Срезы для программы, состояние до объявления и источники"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare
import tape


class TestProjection(unittest.TestCase):
    def test_calendar(self):
        days = tape.dates("2021-12-31")
        self.assertEqual(len(days), 384)
        self.assertEqual(len(days[83:-1]), 300)
        self.assertEqual(
            [days[i] for i in (22, 81, 83, -2)],
            ["1991-11-29", "1996-10-31", "1996-12-31", "2021-11-30"],
        )
        self.assertEqual(tape.dates("1996-12-30")[-1], "1996-11-29")

    def test_two_snapshots(self):
        for d, key, field, value in (
            ("1991-11-29", "AAPL", "relative_volume_20", 0.17511563154382492),
            (
                "1996-12-31",
                "AAMRQ-201312",
                "parkinson_21_annualized",
                0.2595090984582372,
            ),
        ):
            ((date, b, x),) = tape.months([d])
            self.assertEqual(date, d)
            self.assertEqual(len({r["ticker"] for r in b}), 500)
            (ref,) = (r for r in b if r["ticker"] == key)
            (src,) = (r for r in x if r["ticker"] == key)
            self.assertEqual(src["source"], "early")
            self.assertIsNone(ref["values"][field])
            self.assertEqual(src["values"][field], value)

    def test_prefix_events(self):
        def status(day):
            return [
                r["state"]
                for r in tape.event_rows(tape.dates(day))
                if r["ticker"] == "CBE-201211"
            ]

        self.assertEqual(status("2012-11-29"), [])
        self.assertEqual(status("2012-11-30"), ["PENDING"])
        self.assertEqual(status("2012-12-31"), ["PENDING", "REPLACED"])

    def test_strict_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = ["1996-11-29", "1996-12-31"]
            prepare.store(root, "events", ({"day": d, "rows": [d]} for d in days))
            path = root / "events.gz"
            path.write_bytes(path.read_bytes()[:-1])
            self.assertEqual(tape.event_rows(days[:1], root), days[:1])
            with self.assertRaises(ValueError):
                tape.event_rows(days, root)

    def test_missing_not_zero(self):
        row = prepare.values({"momentum_21": 0.0})
        self.assertEqual(row[0], 0)
        self.assertIsNone(row[1])
        with self.assertRaises(ValueError):
            prepare.values({"momentum_21": float("inf")})
