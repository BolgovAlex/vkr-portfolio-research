"""Проверки фиксации входов и датированного отбора"""

import csv
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inputs


def encoded(rows, fields=inputs.CLOSE_FIELDS):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def row(security_id="CUSIP.A", date="2020-03-02"):
    return dict(signal="2020-02-28", date=date, security_id=security_id, source_rows="1",
                source_status="conditional_nominal_vendor_close", source_close_usd="100",
                share_factor_from_anchor="1", cash_failure="false", basis_failure="false", unit="USD",
                unit_evidence="nominal_close_candidate_usd", admissible="OK", admissible_close_usd="100", reason="")


class SelectionTests(unittest.TestCase):
    def test_selects_only_requested_date_and_security(self):
        raw = encoded([row(), row(date="2020-03-03"), row("CUSIP.B"), row("CUSIP.C")])
        selected, issues = inputs.select_prices(raw, {"CUSIP.A", "CUSIP.B"})
        self.assertEqual(set(selected), {"CUSIP.A", "CUSIP.B"})
        self.assertEqual(selected["CUSIP.A"]["date"], "2020-03-02")
        self.assertEqual(issues, [])

    def test_duplicate_and_missing_are_unknown(self):
        selected, issues = inputs.select_prices(encoded([row(), row()]), {"CUSIP.A", "CUSIP.B"})
        self.assertEqual(selected, {"CUSIP.A": None, "CUSIP.B": None})
        self.assertEqual([(i["security_id"], i["status"], i["reason"]) for i in issues],
                         [("CUSIP.A", "UNKNOWN", "duplicate target price"),
                          ("CUSIP.B", "UNKNOWN", "missing target price")])

    def test_bad_header_and_malformed_rows_stop(self):
        with self.assertRaises(inputs.Stop):
            inputs.select_prices(b"signal,date\n2020-02-28,2020-03-02\n", {"CUSIP.A"})
        with self.assertRaises(inputs.Stop):
            inputs.select_prices(encoded([row()]) + b"too,few\n", {"CUSIP.A"})


class LockedTests(unittest.TestCase):
    def test_published_input_chain(self):
        root = Path(__file__).resolve().parents[5]
        locked = inputs.Locked(root)
        rows = inputs.csv_rows(locked.read(inputs.EXITS), inputs.EXIT_FIELDS)
        self.assertEqual(len(rows), 11)
        self.assertEqual(inputs.sha(locked.read(inputs.FROZEN)), inputs.FROZEN_SHA)
        self.assertIn(inputs.KIT, locked.used)
        self.assertNotIn(inputs.CLOSES, locked.used)

    def test_tampering_and_missing_input_stop(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            handoff_path = root / inputs.HANDOFF
            kit_path = root / inputs.KIT
            price_path = "fixture/price.csv"
            kit = ("path,sha256\n" + price_path + "," + inputs.sha(b"good") + "\n").encode()
            kit_path.parent.mkdir(parents=True)
            kit_path.write_bytes(kit)
            handoff = (inputs.sha(kit) + "  " + inputs.KIT + "\n").encode()
            handoff_path.write_bytes(handoff)
            with patch.object(inputs, "HANDOFF_SHA", inputs.sha(handoff)):
                locked = inputs.Locked(root)
                with self.assertRaises(inputs.Stop) as absent:
                    locked.read(price_path)
                self.assertEqual((absent.exception.path, absent.exception.reason), (price_path, "input unavailable"))
                (root / "fixture").mkdir()
                (root / price_path).write_bytes(b"bad")
                with self.assertRaises(inputs.Stop) as changed:
                    locked.read(price_path)
                self.assertEqual((changed.exception.path, changed.exception.reason), (price_path, "input SHA mismatch"))
                with self.assertRaises(inputs.Stop):
                    locked.read("../outside")


if __name__ == "__main__":
    unittest.main(verbosity=2)
