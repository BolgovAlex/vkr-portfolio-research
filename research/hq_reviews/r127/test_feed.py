import os
import shutil
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from math import isfinite
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.resolve()))
import feed


class TestClock(unittest.TestCase):
    def test_strict(self):
        t = datetime(2011, 5, 31, 16, tzinfo=UTC)
        before, after = t - timedelta(minutes=1), t + timedelta(minutes=1)
        self.assertTrue(feed.available(t, before, t))
        for row in (
            (before, after),
            (after, before),
            (before, None),
            (None, before),
            (before, t + timedelta(days=1)),
        ):
            self.assertFalse(feed.available(t, *row))
        with self.assertRaises(ValueError):
            feed.available(t, before, t.replace(tzinfo=None))

    def test_limits(self):
        self.assertEqual(len(feed.dates()), 384)
        self.assertEqual(
            len([s for s in feed.dates() if feed.FIRST <= s <= feed.LAST]), 300
        )
        self.assertEqual(feed.dates(feed.FIRST)[-62], "1991-11-29")
        self.assertEqual(feed.sessions("1991-11-29")[-253], "1990-11-30")
        for day in ("2022-01-31", "2010-03-26"):
            with self.assertRaises(ValueError):
                feed.dates(day)
        with self.assertRaises(ValueError):
            next(feed.frames(feed.END, ".", include=("unknown",)))


@unittest.skipUnless(os.environ.get("R127_DATA"), "Нужна проекция")
class TestFeed(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.environ["R127_DATA"])

    def test_all(self):
        ref = feed.tape.read(feed.HERE / "shared/months.csv")
        total = [0] * 6
        left = {}
        past = []
        for f, r in zip(
            feed.frames(feed.END, self.root, include=feed.STREAMS),
            ref,
            strict=True,
        ):
            day = f["day"]
            self.assertEqual(day, r["day"])
            hist = f["history"]
            if feed.FIRST <= day <= feed.LAST:
                self.assertEqual(len(past[-60:]), 60)
                self.assertTrue(past[-1] < day)
                self.assertEqual(len(set(past[-60:])), 60)
            if hist:
                self.assertEqual(len(hist), len(left))
                self.assertEqual({x["ticker"] for x in hist}, set(left))
                self.assertEqual(
                    {(x["start"], x["end"]) for x in hist}, {(f["start"], day)}
                )
                self.assertTrue(
                    all(
                        set(x["estimates"]) == set(feed.NAMES)
                        and x["start_seen"] == left[x["ticker"]]
                        for x in hist
                    )
                )
                self.assertTrue(
                    all(
                        (v["value"] is None) == (v["reason"] != "OK")
                        for x in hist
                        for v in x["estimates"].values()
                    )
                )
                past.append(day)
            self.assertEqual(len(hist), int(r["members"]))
            left = {x["ticker"]: x["observed"] for x in f["base"]}
            self.assertEqual(len(left), len(f["base"]))
            self.assertEqual(
                [
                    (x["security_id"], x["ticker"], x["provider_ticker"])
                    for x in f["adjusted"]
                ],
                [
                    (x["security_id"], x["ticker"], x["provider_ticker"])
                    for x in f["funds"]
                ],
            )
            for row in f["adjusted"]:
                self.assertEqual(len(row["bars"]), len(f["span"]))
                self.assertTrue(
                    all(
                        bar is None
                        or (
                            isfinite(bar[0])
                            and bar[0] > 0
                            and bar[1]
                            and type(bar[2]) is bool
                        )
                        for bar in row["bars"]
                    )
                )
            self.assertTrue(
                all(
                    x["anchor"] < x["date"]
                    and f["start"] < x["date"] <= day
                    and x["date"] in f["span"]
                    for x in f["nominal"]
                )
            )
            for i, key in enumerate(
                ("members", "any_version", "adjusted", "bars", "entry", "path")
            ):
                total[i] += int(r[key])
        self.assertEqual(
            (len(past), past[0], past[-1]), (359, "1991-12-31", "2021-10-29")
        )
        self.assertEqual(total, [179891, 146267, 64566, 1419624, 31336, 688850])

    def test_physical_prefix(self):
        d = "2010-08-31"
        before = "2010-07-30"

        def get(root):
            return list(feed.frames(d, root, first=before, include=feed.STREAMS))

        ref = get(self.root)
        self.assertTrue(all(ref[-1][k] for k in feed.FIELDS))
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for name in ("r126", "r127", "public"):
                dest = folder / name
                dest.mkdir()
                src = feed.tape.SHARED if name == "public" else self.root.parent / name
                fields = {
                    "r126": ("funds", "early"),
                    "r127": tuple(feed.FIELDS),
                    "public": ("market", "events"),
                }[name]
                for key in fields:
                    index = src / (key + ".csv")
                    shutil.copyfile(index, dest / index.name)
                    row = next(x for x in feed.tape.read(index) if x["day"] == d)
                    with (src / (key + ".gz")).open("rb") as file:
                        (dest / (key + ".gz")).write_bytes(
                            file.read(int(row["start"]) + int(row["size"]))
                        )
                    with self.assertRaises(ValueError):
                        list(feed.tape.blocks(key, ["2010-09-30"], dest))
            original = feed.tape.blocks

            def truncate(name, days, root=feed.tape.SHARED):
                self.assertLessEqual(max(days), d)
                return original(
                    name, days, folder / "public" if root == feed.tape.SHARED else root
                )

            with patch.object(feed.tape, "blocks", truncate):
                self.assertTrue(ref == get(folder / "r127"))
            (folder / "r127/history.csv").write_bytes(b"")
            with self.assertRaises(ValueError):
                get(folder / "r127")


if __name__ == "__main__":
    unittest.main()
