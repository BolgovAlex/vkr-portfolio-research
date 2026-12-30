import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


class TestFeed(unittest.TestCase):
    def test_calendar(self):
        dates = feed.dates()
        self.assertEqual(len(dates), 384)
        self.assertEqual(len([d for d in dates if feed.FIRST <= d <= feed.LAST]), 300)
        self.assertEqual(dates[-1], "2021-12-31")
        self.assertEqual(dates[dates.index(feed.FIRST) - 61], "1991-11-29")
        for bad in ("1991-01-02", "2022-01-31"):
            with self.assertRaises(ValueError):
                feed.dates(bad)

    def test_only_requested(self):
        old = feed.tape.blocks

        def bounded(name, days, *args):
            self.assertEqual(days, ["1992-01-31"])
            return old(name, days, *args)

        with patch.object(feed.tape, "blocks", bounded):
            snap = next(feed.frames("1992-01-31", None, first="1992-01-31"))
            self.assertEqual(len(snap["base"]), 500)
            self.assertNotIn("prices", snap)

    @unittest.skipUnless(os.environ.get("R126_DATA"), "Нужна локальная проекция")
    def test_all(self):
        sessions = feed.sessions()
        pos = {d: i for i, d in enumerate(sessions)}
        summary = feed.tape.read(feed.HERE / "shared/months.csv")
        total = [0] * 3
        for frame, ref in zip(
            feed.frames(feed.END, os.environ["R126_DATA"], include=tuple(feed.FIELDS)),
            summary,
            strict=True,
        ):
            day = frame["day"]
            self.assertEqual(ref["day"], day)
            for column, name in enumerate(("base", "funds", "early")):
                total[column] += len(frame[name])
                self.assertEqual(
                    len(frame[name]),
                    int(ref["index_members" if name == "base" else name]),
                )
            for row in frame["funds"]:
                self.assertEqual(pos[day] - pos[row["first_session"]], 252)
                self.assertEqual(row["count"], 253)
            for row, daily in zip(frame["early"], frame["prices"], strict=True):
                bars = daily.pop("bars")
                self.assertEqual(row, daily)
                self.assertEqual(pos[day] - pos[row["first_session"]], 252)
                self.assertEqual(len(bars), 253)
                self.assertEqual(sum(pair is not None for pair in bars), row["count"])
        self.assertEqual(total, [192406, 64566, 3788])

    @unittest.skipUnless(os.environ.get("R126_DATA"), "Нужна локальная проекция")
    def test_physical_prefix(self):
        root = Path(os.environ["R126_DATA"])
        name = "prices"
        d = "1992-01-31"
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            shutil.copyfile(root / "prices.csv", folder / "prices.csv")
            row = next(
                r for r in feed.tape.read(folder / "prices.csv") if r["day"] == d
            )
            n = int(row["start"]) + int(row["size"])
            with (root / "prices.gz").open("rb") as src:
                (folder / "prices.gz").write_bytes(src.read(n))
            self.assertEqual(
                list(feed.local_rows(name, [d], root)),
                list(feed.local_rows(name, [d], folder)),
            )
            with self.assertRaises(ValueError):
                list(feed.local_rows(name, ["1992-02-28"], folder))
            (folder / "prices.csv").write_bytes(b"")
            with self.assertRaises(ValueError):
                list(feed.local_rows(name, [d], folder))


if __name__ == "__main__":
    unittest.main()
