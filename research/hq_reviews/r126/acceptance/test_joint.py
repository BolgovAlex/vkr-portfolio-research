import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import joint

feed = joint.feed


class TestJoint(unittest.TestCase):
    def test_feature_versions(self):
        day = "1991-11-29"
        row = next(feed.frames(day, None, first=day))
        meta = {"AAPL": {"fields": list(feed.tape.FIELDS)}}
        info = joint.detail(row, "AAPL", meta)
        self.assertEqual(list(info["sources"].values()), ["base"] * 8 + ["early"] * 3)
        self.assertTrue(all(x is not None for x in info["values"].values()))
        versions = joint.feature_versions()
        self.assertEqual(set(versions), {"base", "early", "verified", "yahoo"})
        self.assertTrue(versions["early"]["sha256"].startswith("acd180c7"))
        self.assertIsNone(joint.detail(row, "absent", meta))

    def test_namespace(self):
        f = {"t": {"complete": True, "early253": True, "fund253": False}}
        x = {"t": {"status": "OK", "permno": None, "cusip": "x"}}
        self.assertEqual(joint.screen(f, x)["full_id_depth"], set())
        x["t"]["permno"] = "y"
        self.assertEqual(joint.screen(f, x)["full_id_depth"], {"t"})
        with self.assertRaises(ValueError):
            joint.screen(f, {})

    def test_missing_and_zero(self):
        absent = {"value": None}
        first = {"a": {"s03": absent, "yahoo_long": absent, "fnspid": absent}}
        more = {"a": {"kibot": {"value": 0}, "yahoo": absent}}
        left = {"members": {"a"}, "full_id": set(), "full_id_depth": set()}
        result = joint.early_pair("s", "e", left, first, more)
        self.assertEqual(
            (result["before"], result["added"], result["added_full_id"]), (0, 1, 0)
        )
        with self.assertRaises(ValueError):
            joint.early_pair("s", "e", left, first, {})

    @unittest.skipUnless(os.environ.get("R126_DATA"), "Нужна локальная проекция")
    def test_events(self):
        days = feed.dates()
        state = {}
        prev = None
        phases = {}
        for current in feed.frames(
            "2012-12-31", os.environ["R126_DATA"], include=("funds",), first=days[0]
        ):
            if prev:
                result = joint.advance(prev, current, state)
                state = result["state"]
                for r in result["phases"]:
                    phases.setdefault(r["ticker"], []).append(
                        (current["day"], r["state"])
                    )
            prev = current
        self.assertEqual(
            phases["AGC-200108"],
            [("2001-08-31", "PENDING"), ("2001-08-31", "REPLACED")],
        )
        self.assertEqual(
            phases["CBE-201211"],
            [("2012-11-30", "PENDING"), ("2012-12-31", "REPLACED")],
        )

    @unittest.skipUnless(os.environ.get("R126_DATA"), "Нужна локальная проекция")
    def test_prefix(self):
        local = Path(os.environ["R126_DATA"])
        ref = joint.query(feed.FIRST, "IBM", local)
        self.assertEqual(ref["minima"]["lag_start"], "1990-11-30")
        self.assertEqual(ref["minima"]["full_id"], 85)
        self.assertEqual(ref["minima"]["full_id_depth"], 0)
        self.assertEqual(ref["trading"], "STOP")
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            tape = feed.tape
            original = tape.blocks
            for name in ("market", "events", *feed.FIELDS):
                root = local if name in feed.FIELDS else tape.SHARED
                index = folder / (name + ".csv")
                shutil.copyfile(root / index.name, index)
                row = next(r for r in tape.read(index) if r["day"] == feed.FIRST)
                size = int(row["start"]) + int(row["size"])
                with (root / (name + ".gz")).open("rb") as src:
                    (folder / (name + ".gz")).write_bytes(src.read(size))
                with self.assertRaises(ValueError):
                    list(original(name, ["1997-01-31"], folder))

            def truncated(name, days, root=tape.SHARED):
                self.assertLessEqual(max(days), feed.FIRST)
                return original(name, days, folder if root == tape.SHARED else root)

            with patch.object(tape, "blocks", truncated):
                self.assertEqual(ref, joint.query(feed.FIRST, "IBM", folder))
        with self.assertRaises(ValueError):
            joint.query("1996-11-29", "IBM", local)


if __name__ == "__main__":
    unittest.main()
