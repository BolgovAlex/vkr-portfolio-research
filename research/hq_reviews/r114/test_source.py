"""Проверки до чтения ZIP, только вымышленные строки"""

import importlib.util
import unittest
from pathlib import Path

import pyarrow as pa

spec = importlib.util.spec_from_file_location(
    "source114", Path(__file__).with_name("source.py")
)
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


class Source(unittest.TestCase):
    def setUp(self):
        self.days = pa.array(["20211230", "20211231"])

    def rows(self, dates, keys):
        return pa.record_batch(
            {
                "date": dates,
                "PERMNO": keys,
                "PRC": ["5"] * len(keys),
                "SHRCD": ["10"] * len(keys),
                "EXCHCD": ["2"] * len(keys),
                "RET": [".01"] * len(keys),
            }
        )

    def test_calendar(self):
        dates, ends = s.sessions()
        self.assertEqual(len(ends), 601)
        self.assertEqual(dates[ends[300]], "1996-12-31")
        self.assertEqual((dates[0], dates[-1]), ("1971-01-04", "2021-12-31"))

    def test_isolation(self):
        b = self.rows(["19700101", "2021-12-31", "20220101"], ["bad", "2", "bad"])
        part = s.project(b, self.days)
        self.assertEqual(part["day"].to_pylist(), [1])
        self.assertEqual(part["key"].to_pylist(), [2])
        self.assertNotIn("vwretd", part.column_names)
        self.assertIsNone(s.project(b.slice(2), self.days))

    def test_bad_date(self):
        for d in ("202112", "2021/12/31", None):
            with self.assertRaises((ValueError, TypeError)):
                s.project(self.rows(["20211230", d], ["1", "2"]), self.days)

    def test_bad_id(self):
        for v in ("0", "-1", None, "2.5", "bad"):
            with self.assertRaises(ValueError):
                s.project(self.rows(["20211230", "20211231"], [v, "2"]), self.days)
