"""Второй способ подсчета на четырех срезах без последующих строк"""

import csv
import sys
import traceback
from collections import Counter
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
s = spec_from_file_location("r108_project", HERE / "project.py")
source = module_from_spec(s)
s.loader.exec_module(source)
need = source.need


def direct(records, prices, t):
    grouped = Counter()
    for r in records:
        if r["kind"] is None or r["exchange"] is None:
            continue
        kind, ex = Decimal(r["kind"]), Decimal(r["exchange"])
        if kind not in (10, 11) or ex not in (1, 2, 3):
            continue
        p = r["price"]
        shares = Decimal(r["shares"]) if r["shares"] is not None else None
        size = "UNKNOWN"
        if p is not None and p > 0 and shares is not None and shares > 0:
            value = p * shares * 1000
            size = (
                "SMALL"
                if value < 300000000
                else "MID"
                if value < 2000000000
                else "LARGE"
            )
        code = prices[r["key"]]
        ordered = [code.get(d) for d in range(t, t - 253, -1)]
        q = sum(v == 1 for v in ordered)
        tail = next((i for i, v in enumerate(ordered) if v != 1), 253)
        flag = (
            "blank"
            if p is None
            else "zero"
            if p == 0
            else "positive"
            if p > 0
            else "negative"
        )
        group = (str(int(ex)), size)
        for label, valid in [
            ("n", True),
            (flag, True),
            ("full", q == 253),
            ("signed", all(v in (1, 2) for v in ordered)),
            ("gap1", q == 252),
            ("gap2_5", 248 <= q <= 251),
            ("gap6plus", q < 248),
            ("tail21", tail >= 21),
            ("tail63", tail >= 63),
            ("tail126", tail >= 126),
        ]:
            if valid:
                grouped[*group, label] += 1
    return grouped


def check(folder, ref):
    days, ends = source.calendar()
    with (ref / "groups.csv").open() as f:
        rows = list(csv.DictReader(f))
    for sig in ("1971-12-31", "1996-12-31", "2012-10-31", "2021-11-30"):
        t = days.index(sig)
        need(t in ends, "дата")
        records = pq.read_table(
            folder / "ends.parquet", filters=[("day", "=", t)]
        ).to_pylist()
        prices = {r["key"]: {} for r in records}
        cut = pq.read_table(
            folder / "daily.parquet", filters=[("day", ">=", t - 252), ("day", "<=", t)]
        )
        for k, d, v in zip(
            *(cut[c].to_numpy() for c in ("key", "day", "price")), strict=True
        ):
            if k in prices:
                prices[k][int(d)] = int(v)
        groups = direct(records, prices, t)
        selected = [r for r in rows if r["signal"] == sig]
        need(len(selected) == 12, "корзины")
        for r in selected:
            for field in r.keys() - {"signal", "exchange", "size", "status"}:
                need(
                    int(r[field]) == groups[r["exchange"], r["size"], field], "отличие"
                )
        print("MATCH", sig, "12")


if __name__ == "__main__":
    try:
        check(*map(Path, sys.argv[1:]))
    except Exception as exc:
        raise SystemExit(
            f"STOP {type(exc).__name__} "
            + ",".join(
                str(r.lineno)
                for r in traceback.extract_tb(exc.__traceback__)
                if r.filename == __file__
            )
        ) from None
