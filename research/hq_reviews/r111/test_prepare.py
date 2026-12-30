"""Проверки на искусственной истории до чтения числовой колонки."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame as f


class Cases(unittest.TestCase):
    def setUp(self):
        self.t = 398
        self.cut = datetime(2005, 2, 28, 23, tzinfo=timezone.utc)
        self.flags = {s: {"K": {"price7": "1"}} for s in range(337, 400)}
        self.ready = {(s, "K"): self.cut - timedelta(days=1) for s in range(337, 398)}

    def pool(self):
        return f.complete(self.t, self.flags, self.ready, self.cut, "price7")

    def test_timezone(self):
        self.assertEqual(f.utc("2005-03-01T02:00:00+03:00"), self.cut)
        with self.assertRaises(ValueError):
            f.utc("2005-02-28T23:00:00")

    def test_endpoints(self):
        for s in (337, 396):
            stamp = self.ready.pop((s, "K"))
            self.assertEqual(self.pool(), [])
            self.ready[s, "K"] = self.cut
            self.assertEqual(self.pool(), [])
            self.ready[s, "K"] = stamp
            self.assertEqual(self.pool(), ["K"])

    def test_future(self):
        self.flags.pop(399)
        del self.ready[397, "K"]
        self.assertEqual(self.pool(), ["K"])
        self.flags[398]["K"]["price7"] = "0"
        self.assertEqual(self.pool(), [])

    def test_order(self):
        self.assertEqual(f.choose(list(range(15))), {})
        self.assertEqual(f.choose(list(range(17)))["LAST"], list(range(1, 17)))
        self.assertEqual(
            f.choose(list(range(16)))["FIRST"], f.choose(list(range(16)))["LAST"]
        )

    def test_calendar(self):
        self.assertEqual(
            [f.number(x) for x in ("1996-12", "2000-01", "2005-02", "2021-11")],
            [300, 337, 398, 599],
        )

    def test_exact_parquet_filter(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from projection import project

        dates = [datetime(2006, 1, 31), datetime(2006, 2, 28), datetime(2006, 3, 31)]
        table = pa.table(
            {
                "signal_date": pa.array(
                    [d for d in dates for _ in range(2)], type=pa.timestamp("ns")
                ),
                "security_id": ["A", "B"] * 3,
                "v": [-2.0, 3.0, 5.0, -4.0, -7.0, -8.0],
            }
        )
        selected = [("2006-01-31", "B"), ("2006-02-28", "A")]
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "test.parquet"
            pq.write_table(table, src)
            scan = pq.read_table

            def measured(*args, **kwargs):
                self.assertIsNotNone(kwargs.get("filters"))
                result = scan(*args, **kwargs)
                self.assertEqual(result["v"].to_pylist(), [3.0, 5.0])
                return result

            with patch.object(pq, "read_table", measured):
                self.assertEqual(
                    project(src, selected, "v"),
                    dict(zip(selected, [3.0, 5.0], strict=True)),
                )
            with self.assertRaises(ValueError):
                project(src, selected + [("2006-01-31", "C")], "v")
            pq.write_table(pa.concat_tables([table, table]), src)
            with self.assertRaises(ValueError):
                project(src, selected, "v")
