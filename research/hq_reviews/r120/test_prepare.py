import tempfile
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path

import prepare as p


class Inputs(unittest.TestCase):
    def test_usage(self):
        data = p.read(p.HERE / "shared/accruals.csv")
        self.assertEqual(len(data), 420)
        self.assertEqual(sum(int(r["prior"]) > 0 for r in data), 109)
        pending = [
            r
            for r in data
            if "UNKNOWN" in (r["source_rate_usd_per_share"], r["source_due"])
        ]
        self.assertEqual(
            Counter((r["model"], r["issue"], r["origin"]) for r in pending),
            Counter((m, "3", "2020-10-08") for m in "HBM"),
        )
        self.assertNotIn("amount_micro", data[0])

    def test_stop(self):
        data = p.read(p.HERE / "shared/strict_fe.csv")
        self.assertEqual(
            {r["model"]: Fraction(r["amount_usd"]) for r in data},
            {"H": Fraction("68.25"), "B": 0, "M": Fraction("64.35")},
        )
        self.assertTrue(all(r["decision_status"] == "STOP" for r in data))

    def test_conversions(self):
        gaps = p.read(p.HERE / "shared/bounds.csv")
        self.assertEqual(
            {
                r["issue"]
                for r in gaps
                if r["gap_start_state"] == "CONVERSION_CUTOFF_UNRESOLVED_AT_GAP"
            },
            p.URGENCIES,
        )
        with self.assertRaises(ValueError):
            p.unique(gaps + gaps[:1], "event_id")

    def test_export(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "inputs"
            p.run(out)
            saved = p.HERE / "shared"
            self.assertEqual(
                {r.name: r.read_bytes() for r in out.iterdir()},
                {r.name: r.read_bytes() for r in saved.iterdir()},
            )
