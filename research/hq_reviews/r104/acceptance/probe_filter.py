"""Проверка выходных пакетов PyArrow только на искусственных строках"""

import importlib.util
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pyarrow as pa
import pyarrow.dataset as ds

spec = importlib.util.spec_from_file_location(
    "extract", Path(__file__).resolve().parents[1] / "extract.py"
)
extract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extract)


def check(kind):
    rows = [
        (symbol, datetime(2020, 1, day), 10.0, "TEST")
        for symbol in ("A", "B", "C")
        for day in (2, 3, 6)
    ]
    table = pa.table(
        {
            "ticker": pa.array([r[0] for r in rows], type=kind),
            "date": pa.array([r[1] for r in rows], type=pa.timestamp("ns")),
            "close": [r[2] for r in rows],
            "source": [r[3] for r in rows],
        }
    )
    data = ds.dataset(table)
    seen = []

    class Scanner:
        def to_batches(self, **kwargs):
            for batch in data.to_batches(**kwargs):
                seen.extend(
                    (r["ticker"], r["date"].date().isoformat())
                    for r in batch.to_pylist()
                )
                yield batch

    windows = [
        ("A", ["2020-01-02"], None),
        ("A", ["2020-01-06"], None),
        ("B", ["2020-01-03"], None),
    ]
    with (
        patch.object(ds, "dataset", return_value=Scanner()),
        patch.object(extract.old.lib, "excluded", return_value=[]),
    ):
        result = extract.observe("TEST", windows)
    expected = {(k, d[0]) for k, d, _ in windows}
    if (
        set(seen) != expected
        or len(seen) != 3
        or result != {pair: "TEST" for pair in expected}
    ):
        raise ValueError("STOP TEST filter")
    print(kind, "TEST 3/9")


if __name__ == "__main__":
    check(pa.string())
    check(pa.large_string())
