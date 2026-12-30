"""Однократная проекция опубликованных полей без отбора по наличию данных"""

import csv
import gzip
import json
import math
import sys
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from itertools import groupby
from pathlib import Path

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tape

STAGES = tape.ROOT.parents[1] / "stages"
MARKET = STAGES / "s03/market_features"
HQ = tape.ROOT.parent
KEY = ["signal_date", "archive_ticker"]


def require(cond, text):
    if not cond:
        raise ValueError(text)


def save(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def store(dest, name, stream):
    index = []
    with (dest / (name + ".gz")).open("wb") as out:
        for row in stream:
            raw = json.dumps(row, separators=(",", ":"), allow_nan=False).encode()
            block = gzip.compress(raw, compresslevel=6, mtime=0)
            index.append(
                {
                    "day": row["day"],
                    "start": out.tell(),
                    "size": len(block),
                    "digest": sha256(block).hexdigest(),
                }
            )
            out.write(block)
    save(dest / (name + ".csv"), index)


def rows(source, columns):
    path = MARKET / (source + ".parquet")
    table = pq.read_table(
        path,
        columns=[*KEY, *columns],
        filters=[
            ("signal_date", ">=", datetime(1990, 1, 1)),
            ("signal_date", "<", datetime(2022, 1, 1)),
        ],
    )
    require(table.num_rows == pq.ParquetFile(path).metadata.num_rows, "окно")
    for batch in table.to_batches(max_chunksize=4096):
        for r in batch.to_pylist():
            d, t = r.pop("signal_date"), r.pop("archive_ticker")
            require(
                t and t.strip() == t and d == datetime(d.year, d.month, d.day), "ключ"
            )
            yield d.date().isoformat(), t, r


def values(r):
    v = [r.get(f) for f in tape.FIELDS]
    require(all(x is None or math.isfinite(x) for x in v), "число")
    return v


def supplements():
    extra = defaultdict(list)
    for name, file in zip(
        tape.PRIORITY,
        (
            "early_dated_candle_features",
            "verified_early/features",
            "yahoo_historical/features",
        ),
        strict=True,
    ):
        cols = (
            list(tape.FIELDS[8:])
            if name == "early"
            else [
                *tape.FIELDS,
                "adjusted_close_64_agrees",
                "adjusted_close_253_agrees",
                "blocked_sessions_253",
            ]
        )
        seen = set()
        for d, t, r in rows(file, ["permno", *cols]):
            require(
                (d, t) not in seen and d < "2000-01-01", "повтор или дата дополнения"
            )
            seen.add((d, t))
            a, b = r.get("adjusted_close_64_agrees"), r.get("adjusted_close_253_agrees")
            v = values(r)
            if name != "early":
                require(
                    r["blocked_sessions_253"] == 0
                    and (a or v[-1] is None)
                    and (b or not any(x is not None for x in v[:8])),
                    "сверка единиц",
                )
            require(isinstance(r["permno"], int) and r["permno"] > 0, "ключ дополнения")
            extra[d].append([t, name, str(r["permno"]), a, b, v])
    return extra


def build():
    extra = supplements()
    src = rows("broad_development_features", ["observed_archive_close", *tape.FIELDS])
    number = 0
    for d, group in groupby(src, key=lambda x: x[0]):
        require(d[:7] == f"{1990 + number // 12:04}-{number % 12 + 1:02}", "календарь")
        number += 1
        base = []
        tickers = set()
        for _, ticker, row in group:
            require(
                ticker not in tickers
                and isinstance(row["observed_archive_close"], bool),
                "состав",
            )
            tickers.add(ticker)
            base.append([ticker, row["observed_archive_close"], values(row)])
        candidates = extra.pop(d, [])
        require(all(r[0] in tickers for r in candidates), "дополнение вне состава")
        yield {"day": d, "base": sorted(base), "extra": candidates}
    require(not extra and number == 384, "длина")


def event_stream(days):
    source = HQ / "r115/shared"
    gap = {
        r["event_id"]: r
        for r in tape.read(source / "terms.csv")
        if r["series"] == "GAP"
    }
    dates = {r["event_id"]: r for r in tape.read(source / "dates.csv")}
    require(gap.keys() == dates.keys() and len(gap) == 13, "даты событий")
    events = defaultdict(list)

    def insert(r):
        first = next(d for d in days if d >= r["day"])
        events[first].append(r)

    for r in tape.read(HQ / "r120/acceptance/output/exchanges.csv"):
        key = r["event_id"]
        old = gap[key]
        require(
            old["kind"] == "CONVERSION" and old["gap"] == dates[key]["gap_start"],
            "погашение",
        )
        selected = {
            k: r[k]
            for k in (
                "day",
                "state",
                "cash_claim",
                "whole_claim",
                "fraction_claim",
                "special_claim",
                "free_cash_delta",
                "successor_available_delta",
            )
        }
        insert(
            {
                "event_id": key,
                "ticker": old["issue"],
                "kind": old["kind"],
                "successor": old["successor"],
                **selected,
            }
        )
    for key, old in gap.items():
        if old["kind"] == "VENUE":
            insert(
                {
                    "event_id": key,
                    "ticker": old["issue"],
                    "kind": "VENUE",
                    "day": max(old["effective"], old["gap"]),
                    "state": "UNKNOWN",
                    "successor": "",
                }
            )
    require(
        {r["event_id"] for group in events.values() for r in group} == gap.keys(),
        "покрытие событий",
    )
    for d in days:
        yield {
            "day": d,
            "rows": sorted(events[d], key=lambda r: (r["day"], r["ticker"])),
        }


def run(dest):
    fields = json.loads((STAGES / "s05/early_refresh/protocol.json").read_text())[
        "market_fields"
    ]
    require(tuple(fields) == tape.FIELDS, "перечень полей")
    dest.mkdir(parents=True, exist_ok=False)
    store(dest, "market", build())
    dates = [r["day"] for r in tape.read(dest / "market.csv")]
    save(dest / "dates.csv", [{"day": d} for d in dates])
    store(dest, "events", event_stream(dates))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
