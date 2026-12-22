"""Проверки только на стыках R27"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import connect as c
import hq_controls as checks


class Joint(unittest.TestCase):
    def test_denied_inconsistent_payment(self):
        read = c.rows

        def changed(path):
            rows = read(path)
            if path.name == "archive_full_event_terms.csv":
                next(r for r in rows if r["type"] == c.ledger.PAYMENT)["per_share"] = "0.01"
            return rows

        with patch.object(c, "rows", changed), self.assertRaises(ValueError):
            c.rights("full", c.JAN, c.FEB)

    def test_inventory_must_be_separate(self):
        packet, raw, _ = checks.make_packet(checks.intake.Catalog(c.ROOT), c.inputs.grid(c.ROOT),
                                            "M", "2020-02-28", 7)
        with tempfile.TemporaryDirectory() as work, self.assertRaisesRegex(ValueError, "inventory hash"):
            checks.prepare(packet, raw, "0"*64, Path(work) / "job")

    def test_control_cannot_drop_duplicate(self):
        key = c.rows(c.B / "archive_prefix_events.csv")[0]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            c.index([key, key.copy()], c.EVENT)

    def test_simultaneous(self):
        data = checks.conditions()
        self.assertEqual(len([r for r in data if r["blocked_events"]]), 10)
        self.assertEqual(sum(r["blocked_events"] for r in data), 14)
        self.assertEqual(sum(r["price_gaps"] for r in data), 43)
        self.assertEqual([r["first_symbols"] for r in data if r["simultaneous"] > 1], ["DTE|MRK"])


if __name__ == "__main__":
    unittest.main()
