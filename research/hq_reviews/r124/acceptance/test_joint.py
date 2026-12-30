"""Испытания исторического входа до применения стратегии"""

import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from joint import h, tape


class TestHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = h.query(h.FIRST, joint.FIRST_KEY, matrix=True)

    def test_population(self):
        item = self.first
        roster = item["roster"]
        self.assertEqual(len(item["matrix"]), 500)
        self.assertEqual(set(item["matrix"]), set(item["ranks"]))
        self.assertIn("TEN-199612", roster["exited"])
        self.assertIn("TEN-202211", roster["entered"])
        self.assertEqual(len(roster["incomplete"]), 327)
        self.assertIn(joint.FIRST_KEY, roster["incomplete"])
        self.assertEqual(item["trading"], "STOP")
        self.assertEqual(item["availability"], "UNKNOWN")

    def test_ranks_after_all_donors(self):
        item = self.first
        self.assertEqual(item["current"]["values"][joint.PARK], 0.2595090984582372)
        self.assertEqual(item["rank"][joint.PARK], Fraction(14, 61))
        self.assertIsNone(item["rank"]["relative_volume_20"])
        self.assertEqual(item["ranks"]["T"][joint.PARK], -Fraction(13, 305))
        _, base, _ = next(tape.months([h.FIRST]))
        self.assertEqual(h.ranks(base)["T"][joint.PARK], 0)

    def test_asof(self):
        for day in ("1996-11-29", "1997-01-01", "2021-12-31"):
            with self.assertRaises(ValueError):
                h.query(day, "AAPL")
        self.assertEqual(len(self.first["history"]), 60)
        self.assertEqual(self.first["history"][-1]["day"], "1996-10-31")
        self.assertFalse(self.first["transitions"])

    def test_absence(self):
        item = h.query(h.FIRST, "TEN-199612")
        self.assertIsNone(item["current"])
        self.assertIsNone(item["rank"])
        self.assertIn("TEN-199612", item["roster"]["exited"])

    def test_mutation(self):
        day, b, e = next(tape.months([h.FIRST]))
        result = h.enrich(b, e)
        row = next(x for x in result if x["ticker"] == joint.FIRST_KEY)
        for f in ("relative_volume_20", joint.PARK, "momentum_21"):
            prior = row["values"][f]
            row["values"][f] = 0.0
            with self.assertRaisesRegex(ValueError, f):
                joint.audit(day, b, e, result)
            row["values"][f] = prior
        row["sources"][joint.PARK] = "base"
        with self.assertRaisesRegex(ValueError, joint.PARK):
            joint.audit(day, b, e, result)

    def test_physical_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("dates", "market", "events"):
                path = tape.SHARED / (name + ".csv")
                rows = [r for r in tape.read(path) if r["day"] <= h.FIRST]
                joint.csv_file(root / path.name, rows)
                if name != "dates":
                    last = rows[-1]
                    size = int(last["start"]) + int(last["size"])
                    binary = path.with_suffix(".gz")
                    with binary.open("rb") as src:
                        (root / binary.name).write_bytes(src.read(size))
            self.assertEqual(
                h.query(h.FIRST, joint.FIRST_KEY, root, matrix=True), self.first
            )
            with (root / "market.gz").open("r+b") as out:
                out.seek(-1, 2)
                out.truncate()
            with self.assertRaisesRegex(ValueError, h.FIRST):
                h.query(h.FIRST, joint.FIRST_KEY, root)

    def test_separate_exchange(self):
        prior = h.query("2012-11-30", "CBE-201211")
        after = h.query("2012-12-31", "CBE-201211")
        prev = prior["transitions"]["CBE-201211"]
        final = after["transitions"]["CBE-201211"]
        self.assertEqual(prev["event"]["state"], "PENDING")
        self.assertIsNone(prev["exit_day"])
        self.assertEqual(final["exit_day"], "2012-12-31")
        self.assertEqual(final["event"]["cash_claim"], "783/20")
        self.assertEqual(final["event"]["free_cash_delta"], "0")
        self.assertIsNone(after["current"])
