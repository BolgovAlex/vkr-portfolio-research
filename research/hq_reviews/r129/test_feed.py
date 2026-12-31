import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


class TestClock(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(len(feed.DAYS), 300)
        self.assertEqual((feed.DAYS[0], feed.DAYS[-1]), ("1996-12-31", "2021-11-30"))
        for bad in (feed.END, "2004-02-01", "2022-01-31"):
            with self.assertRaises(ValueError):
                next(feed.signals(".", through=bad))
        with self.assertRaises(ValueError):
            next(feed.outcomes(".", first=feed.FIRST))
        with self.assertRaises(ValueError):
            next(feed.accounts(".", through=feed.FIRST))

    def test_unknown(self):
        r = {"permno": None, "cusip": "ZZ", "values": dict.fromkeys(feed.FIELDS, 0)}
        self.assertTrue(feed.eligible(r, 11))
        r["values"][feed.FIELDS[-1]] = None
        self.assertFalse(feed.eligible(r, 11))
        self.assertTrue(feed.eligible(r))
        r["cusip"] = None
        self.assertFalse(feed.eligible(r))


@unittest.skipUnless(os.environ.get("R129_DATA"), "Нужна проекция")
class TestInputs(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.environ["R129_DATA"])

    def test_counts(self):
        members = core = full = known = leaving = count = 0
        for a, b in zip(feed.signals(self.root), feed.outcomes(self.root), strict=True):
            count += 1
            self.assertEqual(a["day"], b["start"])
            self.assertEqual(set(a), {"day", "members"})
            self.assertEqual(a["members"].keys(), b["rows"].keys())
            for key, member in a["members"].items():
                members += 1
                core += feed.eligible(member)
                full += feed.eligible(member, 11)
                self.assertEqual(
                    set(member),
                    {
                        "values",
                        "sources",
                        "observed",
                        "permno",
                        "cusip",
                        "status",
                        "reason",
                    },
                )
                self.assertEqual(tuple(member["values"]), feed.FIELDS)
                out = b["rows"][key]
                self.assertEqual(set(out["values"]), set(feed.VERSIONS))
                self.assertEqual(set(out["reasons"]), set(feed.VERSIONS))
                known += any(v is not None for v in out["values"].values())
                leaving += out["leaving"]
        self.assertEqual(
            (count, members, core, full, known, leaving),
            (300, 150401, 63800, 60849, 132524, 646),
        )

    def test_two_final_months(self):
        for x, n in zip(
            feed.outcomes(self.root, first="2021-11-30"), (419, 415), strict=True
        ):
            self.assertEqual(
                sum(r["values"]["s02"] is not None for r in x["rows"].values()), n
            )
            for r in x["rows"].values():
                self.assertTrue(
                    all(
                        r["values"][k] is None and r["reasons"][k] == "NOT_PREPARED"
                        for k in feed.previous.NAMES
                    )
                )

    def test_prefix(self):
        for end in ("2021-10-29", "2021-11-30"):
            expected = next(feed.signals(self.root, first=end, through=end))
            with tempfile.TemporaryDirectory() as path:
                p = Path(path)
                src = self.root / "signals.csv"
                shutil.copyfile(src, p / src.name)
                row = next(x for x in feed.previous.tape.read(src) if x["day"] == end)
                with (self.root / "signals.gz").open("rb") as f:
                    (p / "signals.gz").write_bytes(
                        f.read(int(row["start"]) + int(row["size"]))
                    )
                self.assertEqual(
                    next(feed.signals(p, first=end, through=end)), expected
                )
                (p / "outcomes.csv").write_bytes(b"bad")
                self.assertEqual(
                    next(feed.signals(p, first=end, through=end)), expected
                )
                if end != feed.LAST:
                    with self.assertRaises(ValueError):
                        next(feed.signals(p, first=feed.LAST))
                (p / "signals.csv").write_bytes(b"")
                with self.assertRaises(ValueError):
                    next(feed.signals(p, first=end, through=end))


if __name__ == "__main__":
    unittest.main()
