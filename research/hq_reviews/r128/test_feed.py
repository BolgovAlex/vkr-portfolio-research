import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.resolve()))
import feed


class TestClock(unittest.TestCase):
    def test_timing(self):
        stamp = "2012-01-31T21:59:00+00:00"
        d = stamp[:10]
        row = {"label_end_date": "2011-12-30", "available_at_utc": stamp}
        self.assertTrue(feed.usable_at(row, d, stamp))
        self.assertFalse(feed.usable_at(row, d, None))
        self.assertFalse(feed.usable_at(dict(row, label_end_date=d), d, stamp))
        self.assertFalse(feed.usable_at(row, d, stamp.replace("21:59", "21:58")))
        self.assertFalse(feed.usable_at(dict(row, available_at_utc=None), d, stamp))
        with self.assertRaises(ValueError):
            feed.usable_at(row, d, stamp[:19])
        for names in (["panel", "panel"], ["raw"]):
            with self.assertRaises(ValueError):
                next(feed.frames(feed.END, ".", include=names))


@unittest.skipUnless(os.environ.get("R128_DATA"), "Нужна проекция")
class TestFeed(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.environ["R128_DATA"])

    def test_all(self):
        from collections import Counter

        totals = Counter()
        ref = feed.tape.read(feed.HERE / "shared/months.csv")
        for frame, count in zip(
            feed.frames(feed.END, self.root, include=("panel", "actions")),
            ref,
            strict=True,
        ):
            day = frame["day"]
            self.assertEqual(day, count["day"])
            counts = Counter(x["source"] for x in frame["actions"])
            counts.update(
                {
                    "clock": int(bool(frame["decision_at"])),
                    "panel": len(frame["panel"]),
                    "blocked": sum(bool(r["quarantine"]) for r in frame["panel"]),
                }
            )
            for k, v in count.items():
                if k != "day":
                    self.assertEqual(counts[k], int(v))
            totals.update(counts)
            for x in frame["actions"]:
                self.assertTrue(frame["start"] < x["day"] <= day)
                for k in ("pay_date", "payable_on", "first_regular_way_date"):
                    if x.get(k):
                        self.assertLessEqual(x[k], feed.END)
                if x["source"] in ("base", "correction"):
                    self.assertLess(x["signal_date"], x["day"])
            for x in frame["panel"]:
                self.assertEqual(x["label_end_date"], day)
                self.assertEqual(x["signal_date"], frame["start"])
                self.assertLessEqual(x["available_at_utc"][:10], feed.END)
                self.assertLessEqual(set(x["quarantine"]), {"admission", "label"})
        self.assertEqual(
            totals,
            {
                "clock": 264,
                "panel": 63627,
                "blocked": 162,
                "base": 9243,
                "correction": 61,
                "overlay": 348,
                "split": 4,
                "distribution": 1,
            },
        )

    def test_physical_prefix(self):
        d = "2010-08-31"
        before = "2010-07-30"

        def get(root):
            return list(feed.frames(d, root, first=before, include=feed.STREAMS))

        ref = get(self.root)
        self.assertTrue(all(ref[-1][k] for k in ("panel", "actions")))
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for name in ("r126", "r127", "r128", "public"):
                dest = folder / name
                dest.mkdir()
                src = feed.tape.SHARED if name == "public" else self.root.parent / name
                fields = {
                    "r126": ("funds", "early"),
                    "r127": ("history", "nominal"),
                    "r128": ("panel", "actions"),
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
                self.assertTrue(ref == get(folder / "r128"))
            (folder / "r128/panel.csv").write_bytes(b"")
            with self.assertRaises(ValueError):
                get(folder / "r128")


if __name__ == "__main__":
    unittest.main()
