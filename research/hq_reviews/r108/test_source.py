"""Синтетические проверки до применения закрытого модуля на другом срезе"""

import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import numpy as np
import pyarrow as pa

s = spec_from_file_location("r108_aggregate", Path(__file__).with_name("aggregate.py"))
a = module_from_spec(s)
s.loader.exec_module(a)
p = a.source


class TestSource(unittest.TestCase):
    def test_isolate(self):
        dates = pa.array(["19710104", "19710105"])
        raw = pa.record_batch(
            {
                "date": ["1970-01-02", "1971-01-04", "19710105", "1971-01-06"],
                "PRC": ["ignored", "-1", "0", "ignored"],
            }
        )
        batch, t = p.isolate(raw, dates)
        self.assertEqual(t.to_pylist(), [0, 1])
        self.assertEqual(batch["PRC"].to_pylist(), ["-1", "0"])

    def test_disagree(self):
        with self.assertRaisesRegex(ValueError, "сессия"):
            p.isolate(
                pa.record_batch({"date": ["1971-01-05"]}),
                pa.array(["19710104", "19710106"]),
            )

    def test_codes(self):
        result = a.eligible(
            np.array([10, 11, 10, 12, 11, -999]), np.array([3, 1, 7, 3, -999, 2])
        )
        self.assertEqual(result.tolist(), [3, 1, -3, -2, -1, -1])

    def test_buckets(self):
        r = pa.table(
            dict(
                price=["10", "10", "100", "99.999999", "0", "-4", None, "5"],
                shares=["30000", "29999", "20000", "20000", "4", "3", "2", None],
            )
        )
        self.assertEqual(a.classify(r).tolist(), [1, 0, 2, 1, 3, 3, 3, 3])

    def test_distinct_holes(self):
        data = np.ones((5, 253), dtype="u1")
        data[1, -1] = 2
        data[2, -1] = 4
        data[3, -1] = 3
        data[4, 0] = 0
        args = (
            np.arange(5),
            np.array([10] * 5),
            np.ones(5, dtype="i1"),
            np.array([1, 3, 3, 3, 1]),
        )
        r, groups, _, _ = a.snapshot("d", data, *args)
        self.assertEqual(
            (r["full"], r["signed"], r["gap1"], r["tail126"]), (1, 2, 4, 2)
        )
        self.assertEqual((r["negative"], r["zero"], r["blank"]), (1, 1, 1))
        data[:, 0] = 0
        r, groups, _, _ = a.snapshot("d", data, *args)
        self.assertIsNone(r["full"])
        self.assertIsNone(groups[0]["gap6plus"])
        self.assertEqual((r["status"], r["n"]), ("UNKNOWN", 5))

    def test_flow(self):
        old = np.ones(6, dtype="i1")
        code = np.array([0, -1, -2, 2, 1, 3])
        filled = np.array([False] * 5 + [True])
        r = a.flow(
            "d",
            "e",
            old,
            code,
            old.astype(bool),
            filled,
            np.array([0, 2, 1, 1, 4, 1]),
            True,
        )
        self.assertEqual(
            (
                r["absent"],
                r["unknown_code"],
                r["excluded"],
                r["swap"],
                r["full_broken"],
                r["full_no_positive"],
                r["full_exit_positive"],
            ),
            (1, 1, 1, 2, 2, 3, 1),
        )
