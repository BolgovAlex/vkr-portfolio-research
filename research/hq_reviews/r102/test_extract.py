"""Технические пробы подготовительного шага с искусственными входами"""

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import extract as e
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


class Extract(unittest.TestCase):
    def test_future(self):
        days = [(datetime.date(1999, 1, 1) + datetime.timedelta(i)).isoformat() for i in range(255)]
        names = ["A", "B", "UAWGQ-200303"]
        roster = {k: [("1999-01-01", "2000-01-01")] for k in names}
        a = np.arange(1, 256, dtype=float)[None, :].repeat(3, axis=0)
        valid = np.ones_like(a, dtype=bool)
        q = (valid, a, valid, valid.astype(int))
        before = e.snapshot(names, roster, days, 252, q)
        self.assertEqual(before[0][-1][-4:], [1, None, None, None])
        self.assertAlmostEqual(before[1][0][2], 253 / 232 - 1)
        self.assertAlmostEqual(before[1][0][3], 252)
        a[:, 253:] = np.nan
        valid[:, 253:] = False
        roster["B"] = [("1999-01-01", days[253])]
        self.assertEqual(before, e.snapshot(names, roster, days, 252, q))
        self.assertEqual(before, e.snapshot(names, roster, days[:253], 252, tuple(x[:, :253] for x in q)))
        self.assertEqual(list(e.outcomes(names, roster, days, 252, 254, q))[1][-1], 0)

    def test_data_filter(self):
        data = [
            dict(
                date=datetime.datetime.fromisoformat(d),
                ticker="X",
                source="test",
                open=1.0,
                high=2.0,
                low=1.0,
                close=1.0,
                volume=100.0,
                adj_close=1.0,
            )
            for d in ("2019-01-02", "2019-01-03", "2019-01-04", "2019-01-07", "2022-01-03")
        ]
        data[1]["source"] = "carried-patch"
        data[3]["volume"] = 0.0
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(e, "excluded", return_value=[("X", "2019-01-04", "2019-01-04")]),
        ):
            path = Path(work) / "test.parquet"
            pq.write_table(
                pa.Table.from_pylist(data).cast(
                    pa.schema(
                        [
                            (
                                k,
                                pa.large_string()
                                if k == "ticker"
                                else pa.Table.from_pylist(data).schema.field(k).type,
                            )
                            for k in data[0]
                        ]
                    )
                ),
                path,
            )
            c, a, b, _ = e.read_prices(path, [r["date"].date().isoformat() for r in data], ["X"])
            self.assertEqual(c[0].tolist(), [True, False, False, True, False])
            self.assertEqual(b[0].tolist(), [True, False, False, False, False])
            self.assertTrue(np.all(np.isnan(a[0, [1, 2, 4]])))

    def test_streak(self):
        self.assertEqual(
            e.run_length(np.array([[0, 1, 1], [1, 1, 1], [1, 0, 0]], dtype=bool)).tolist(), [2, 3, 0]
        )
