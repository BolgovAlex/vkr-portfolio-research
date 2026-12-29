import gzip
import io
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.fspath(Path(__file__).parent))
import project as p


class Tests(unittest.TestCase):
    def test_limit(self):
        for d in ("2026-12-29T06:31:59+00:00", "2026-12-29T17:55:00+00:00"):
            with self.assertRaises(ValueError):
                p.allowed(datetime.fromisoformat(d))
        p.allowed(datetime.fromisoformat("2026-12-29T06:32:00+00:00"))

    def test_exact(self):
        raw = b"date,symbol,security_id,amount_usd,record_date,pay_date,evidence_grade,source_url\n2021-12-05,AB,x,1,2021-12-08,2022-01-05,filing,z\n2021-12-05,A,x,2,2021-12-08,2022-01-05,filing,z\n2021-12-06,A,x,1,2021-12-08,,filing,z\n"
        records = list(
            p.select(
                dict(group="terms", path="file"),
                raw,
                {("2021-12-05", "A"): ["2021", "sig", "2021-12-05", "id", "A"]},
            )
        )
        self.assertEqual(len(records), 1)
        record = dict(zip(p.COLS, records[0]))
        self.assertEqual((record["amount_usd"], record["pay"], record["source_id"]), ("2", "OUTSIDE", "x"))
        self.assertEqual(record["announced"], "")

    def test_header(self):
        src = dict(path="2019-01-03.csv.gz", oid="abc")
        data = gzip.compress(b"Jan 03 2019\nSymbol,Example\nabc,private\n")
        self.assertNotIn("private", repr(p.header(src, io.BytesIO(data), {})))
        with self.assertRaises(ValueError):
            p.header(src, io.BytesIO(data), {("2019-01-03", "A"): []})

    def test_dates(self):
        self.assertEqual(p.safe("", "2019"), "")
        with self.assertRaises(ValueError):
            p.safe("2019-02-29", "2019")
        with self.assertRaises(ValueError):
            list(p.select(dict(group="terms"), b"date,symbol\n", {}))

    def test_limit_two_lines(self):
        src = io.BytesIO(gzip.compress(b"Jan 03 2019\nSymbol,Example\n" + bytes(range(256)) * 100))
        self.assertEqual(p.prefix(src), [b"Jan 03 2019\n", b"Symbol,Example\n"])
        self.assertLess(src.tell(), len(src.getvalue()) // 2)

    def test_currency(self):
        targets = {("2019-05-31", "NEE"): ["2019", "sig", "2019-05-31", "id", "NEE"]}
        for curr in ("CAD", "USD", ""):
            raw = (
                "event_date,source_symbol,amount_or_ratio,currency,record_date,pay_date,evidence_scope,source_url,event_type\n2019-05-31,NEE,1.25,"
                + curr
                + ",2019-06-03,2019-06-17,filing,z,dividends\n"
            ).encode()
            rows = list(p.select(dict(group="acceptance", path="file"), raw, targets))
            r = dict(zip(p.COLS, rows[0]))
            self.assertEqual((r["amount_usd"], r["unit_field"], r["raw_value"]), ("", curr, "1.25"))
            self.assertEqual(next(p.coverage(targets, rows))[-1], "NO_USD_ROW")
        self.assertEqual(next(p.coverage(targets, []))[-3:], [0, 0, "ABSENT"])
