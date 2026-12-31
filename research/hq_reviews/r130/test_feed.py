import os
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r130 import feed


class Rules(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(len(feed.DAYS), 300)
        self.assertEqual(feed.dates_for(feed.FIRST)[0], "1991-12-31")
        self.assertEqual(feed.dates_for(feed.FIRST)[-1], "1996-11-29")
        self.assertEqual(feed.dates_for(feed.LAST)[-1], "2021-10-29")
        for day in feed.DAYS:
            ends = feed.dates_for(day)
            self.assertTrue(len(set(ends)) == 60 and max(ends) < day)
        with self.assertRaises(ValueError):
            feed.dates_for(feed.END)

    def test_identity_and_limits(self):
        def row(c):
            return {
                "values": dict.fromkeys(feed.FIELDS, 1),
                "permno": "1" + c,
                "cusip": c,
            }

        signal = {"members": {"X": row("a"), "A": row("b"), "C": row("b")}}
        self.assertEqual(feed.select(signal, "V16"), ("A", "C", "X"))
        self.assertEqual(feed.select(signal, "C16"), ("X",))
        self.assertEqual(sum(feed.shares(signal, ("A", "C")).values()), Fraction(1, 5))
        self.assertEqual(sum(feed.shares(signal, ()).values()), 0)
        with self.assertRaises(ValueError):
            feed.shares(signal, ("A", "A"))
        with self.assertRaises(ValueError):
            feed.shares(signal, ("Y",))

    def test_no_blend(self):
        a, b = {"day": "1995-01-31"}, {"day": "1995-02-28"}
        x = {"snapshot": None, "early_s03": 0, "any_known": True}
        self.assertFalse(feed.usable(a, x, "BASE"))
        self.assertTrue(feed.usable(a, x, "EARLY"))
        self.assertFalse(feed.usable(b, x, "EARLY"))
        self.assertTrue(feed.usable(b, x, "ANY"))
        with self.assertRaises(ValueError):
            feed.usable(a, x, "best")


@unittest.skipUnless(os.getenv("R130_DATA"), "Нужна частная проекция")
class Data(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.environ["R130_DATA"])

    def test_windows(self):
        totals = Counter()
        ends = set()
        for signal, history in feed.windows(self.root):
            self.assertEqual(len(history), 60)
            self.assertEqual(feed.DAYS[totals["dates"]], signal["day"])
            totals["dates"] += 1
            for pair in history:
                if pair["day"] in ends:
                    continue
                ends.add(pair["day"])
                for row in pair["rows"].values():
                    totals["members"] += 1
                    for sample in feed.SAMPLES:
                        totals[sample] += feed.usable(pair, row, sample)
            for mode in ("CORE", "V16", "C16"):
                selection = feed.select(signal, mode)
                w = feed.shares(signal, selection)
                self.assertEqual(
                    sum(w.values()), min(Fraction(4, 5), Fraction(len(selection), 10))
                )
                totals[mode] += len(selection)
                totals[mode + "8"] += len(selection) >= 8
        self.assertEqual(len(ends), 359)
        self.assertEqual(
            totals,
            Counter(
                dates=300,
                members=179891,
                BASE=129076,
                EARLY=136598,
                ANY=146267,
                CORE=63800,
                V16=4567,
                C16=3975,
                CORE8=284,
                V168=283,
                C168=246,
            ),
        )

    def test_prefix(self):
        day = feed.FIRST
        full = next(feed.windows(self.root, through=day))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "r130"
            for name, end, origin in (
                ("past", feed.dates_for(day)[-1], self.root),
                ("signals", day, self.root.parent / "r129"),
            ):
                new = root.parent / origin.name
                new.mkdir()
                index = origin / (name + ".csv")
                shutil.copyfile(index, new / index.name)
                row = next(
                    x
                    for x in feed.previous.previous.tape.read(index)
                    if x["day"] == end
                )
                with (origin / (name + ".gz")).open("rb") as f:
                    (new / (name + ".gz")).write_bytes(
                        f.read(int(row["start"]) + int(row["size"]))
                    )
            self.assertEqual(full, next(feed.windows(root, through=day)))
            (root.parent / "r129/outcomes.csv").write_bytes(b"bad")
            self.assertEqual(full, next(feed.windows(root, through=day)))
            (root / "past.csv").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                next(feed.windows(root, through=day))


if __name__ == "__main__":
    unittest.main()
