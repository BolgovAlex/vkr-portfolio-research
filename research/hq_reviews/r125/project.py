"""Однократная производная открытого снимка. Цены не публикуются"""

import hashlib
import json
import math
import sys
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pairs
from pairs import tape
from prepare import store

PASSPORT = (
    pairs.HERE.parents[1]
    / "mop_dynamic_policy/transfer_feature_identity_2019/snapshot.json"
)


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def point(r):
    if r is None:
        return "MISSING", None
    if r["source"] not in pairs.SOURCES:
        return "EXCLUDED", None
    for k in ("close", "adj_close"):
        v = r[k]
        if v is None or not math.isfinite(v) or v <= 0:
            return "INVALID", None
    return r["source"], float(r["adj_close"])


def extract(path, days):
    meta = json.loads(PASSPORT.read_text())
    check(path.stat().st_size == meta["bytes"], "Размер снимка")
    with path.open("rb") as src:
        check(
            hashlib.file_digest(src, "sha256").hexdigest() == meta["sha256"], "Версия"
        )
    pf = pq.ParquetFile(path)
    check(pf.metadata.num_rows == meta["raw_rows"], "Строки")
    col = pf.schema_arrow.field("date").type
    check(
        pa.types.is_date(col) or (pa.types.is_timestamp(col) and col.tz is None),
        "Календарь",
    )
    stamps = [datetime.fromisoformat(d) for d in days]
    if pa.types.is_date(col):
        stamps = [d.date() for d in stamps]
    table = pq.read_table(
        path,
        columns=["date", "ticker", "source", "close", "adj_close"],
        filters=[("date", "in", stamps)],
    )
    result = {d: {} for d in days}
    for batch in table.to_batches(max_chunksize=4096):
        for r in batch.to_pylist():
            d, t = r["date"].isoformat()[:10], r["ticker"]
            check(d in result and t and t not in result[d], "Дата или повтор")
            result[d][t] = point(r)
    check(all(result.values()), "Пустое закрытие")
    return result


def pack(s, e, start, end, quotes, events):
    through = {r["ticker"] for r in events}
    data = []
    for t, seen in sorted(start.items()):
        status = ("SEEN" if end[t] else "NO_CLOSE") if t in end else "OUTSIDE"
        left, x = quotes[s].get(t, ("MISSING", None))
        right, y = quotes[e].get(t, ("MISSING", None))
        factor = None
        if (
            seen
            and status == "SEEN"
            and t not in through
            and left == right
            and left in pairs.SOURCES
        ):
            factor = y / x
            check(math.isfinite(factor) and factor > 0, "Некорректное отношение")
        data.append([t, seen, status, left, right, t in through, factor])
    return {"day": s, "end": e, "rows": data, "events": events}


def reference(s, e, old, new, left, right, events):
    status = {r["ticker"]: ("SEEN" if r["observed"] else "NO_CLOSE") for r in new}
    rows = []
    for r in old:
        ticker = r["ticker"]
        final = status.get(ticker, "OUTSIDE")
        a, u = left.get(ticker, ("MISSING", None))
        b, v = right.get(ticker, ("MISSING", None))
        crossed = any(event["ticker"] == ticker for event in events)
        unknown = (
            not r["observed"]
            or final != "SEEN"
            or crossed
            or u is None
            or v is None
            or a != b
        )
        rows.append(
            [ticker, r["observed"], final, a, b, crossed, None if unknown else v / u]
        )
    return {"day": s, "end": e, "rows": sorted(rows), "events": events}


def digest(block):
    return hashlib.sha256(
        json.dumps(block, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def project(days, quotes, expected):
    previous = None
    for (d, base, _), ev in zip(
        tape.months(days), tape.blocks("events", days), strict=True
    ):
        members = {r["ticker"]: r["observed"] for r in base}
        check(len(base) == len(members) > 0, "Ключи R124")
        if previous is not None:
            s, start, old, prior = previous
            active = [
                r
                for r in prior + ev["rows"]
                if s <= r["day"] <= d and r["ticker"] in start
            ]
            result = pack(s, d, start, members, {s: quotes[s], d: quotes[d]}, active)
            other = reference(s, d, old, base, quotes[s], quotes[d], active)
            check(result == other, "Проверка двух дат")
            expected[s] = (d, digest(other))
            yield result
        previous = d, members, base, ev["rows"]


def windows(dest, expected):
    dates = pairs.signals()
    check(len(dates) == 300, "Число решений")
    output = {}
    for block in tape.blocks("pairs", list(expected), dest):
        output[block["day"]] = (block["end"], digest(block))
    for day in dates:
        days = tape.dates(day)
        starts = pairs.span(day)[-60:]
        check(len(starts) == 60 and starts == days[-62:-2], "Окно")
        for s, e in zip(starts, days[-61:-1], strict=True):
            check(
                e < day and output[s] == expected[s] and output[s][0] == e,
                "Срез после записи",
            )


def run(path, dest):
    days = tape.dates("2021-10-29")[22:]
    check(
        len(days) == 360
        and days[:-1] == pairs.span(pairs.LAST)
        and days[-1] == "2021-10-29",
        "Даты",
    )
    dest.mkdir()
    quotes = extract(path, days)
    expected = {}
    store(dest, "pairs", project(days, quotes, expected))
    windows(dest, expected)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
