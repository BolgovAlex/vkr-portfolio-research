"""Проверки единственного входа и отказа при повреждении"""

import csv
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader

ROOT = Path(__file__).resolve().parents[5]


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=loader.FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def item(**changes):
    return {"model": "H", "signal": "2020-02-28", "security_id": "TEST.ID", "symbol": "TEST",
            "shares": "2", "mark_usd": "100.00", "sell_limit_cents": "9500", "authorization": "NOT_GRANTED",
            **changes}


class LimitsTests(unittest.TestCase):
    def test_pinned_input_and_key_coverage(self):
        original_read = Path.read_bytes
        data_reads = []

        def audited_read(path):
            data_reads.append(path.resolve())
            return original_read(path)

        with patch.object(Path, "read_bytes", audited_read):
            rows = loader.read_limits(ROOT)
        self.assertEqual(data_reads, [(ROOT / loader.LIMITS).resolve()])
        self.assertEqual(len(rows), 11)
        self.assertEqual(len({(r["model"], r["signal"], r["security_id"]) for r in rows}), 11)
        self.assertTrue(all(r["authorization"] == "NOT_GRANTED" for r in rows))

    def test_absent_or_tampered_input_stops_with_path(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(loader.Stop) as absent:
                loader.read_limits(temp)
            self.assertEqual((absent.exception.reason, absent.exception.key["path"]),
                             ("limits input unavailable", loader.LIMITS))
            path = Path(temp) / loader.LIMITS
            path.parent.mkdir(parents=True)
            path.write_bytes(csv_bytes([item()]))
            with self.assertRaises(loader.Stop) as altered:
                loader.read_limits(temp)
            self.assertEqual((altered.exception.reason, altered.exception.key["path"]),
                             ("limits SHA mismatch", loader.LIMITS))

    def test_duplicate_and_invalid_values_stop(self):
        with self.assertRaises(loader.Stop):
            loader.parse_limits(csv_bytes([item(), item()]))
        for change in ({"shares": "0"}, {"shares": "2.5"}, {"mark_usd": ""},
                       {"sell_limit_cents": "0"}, {"authorization": "GRANTED"},
                       {"signal": "2020-01-31"}, {"security_id": ""}):
            with self.subTest(change=change), self.assertRaises(loader.Stop):
                loader.parse_limits(csv_bytes([item(**change)]))

    def test_bad_header_stops(self):
        with self.assertRaises(loader.Stop):
            loader.parse_limits(b"model,signal\nH,2020-02-28\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
