"""Закрытая подготовка. Все цены и имена остаются вне публичных таблиц."""

import csv
import hashlib
import importlib.util
import itertools
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / "r102"
BEGIN = "1965-01-01"
LIMIT = "2021-12-31"
DIGEST = "1e22ffca5e15d52872912413c55e64ead85bbb835e2148f5bbaaf84f33ea7cd0"


def reuse():
    spec = importlib.util.spec_from_file_location("r102_extract", PREV / "extract.py")
    ext = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ext)
    ext.need(ext.STOP == LIMIT, "даты версии")
    ext.START = BEGIN
    return ext


lib = reuse()
need = lib.need


def spans(records):
    roster = defaultdict(list)
    for symbol, start, end in records:
        need(
            symbol and start and start <= LIMIT and start < end and end > BEGIN,
            "интервал",
        )
        roster[symbol].append((start, min(end, "2022-01-01")))
    for legs in roster.values():
        legs.sort()
        need(
            all(p[1] <= q[0] for p, q in itertools.pairwise(legs)),
            "пересекающиеся интервалы",
        )
    need(roster and len({lib.token(v) for v in roster}) == len(roster), "серии")
    return dict(roster)


def membership(file):
    import pyarrow.dataset as ds

    start, end = ds.field("start"), ds.field("end")
    table = ds.dataset(str(file), format="parquet").to_table(
        filter=(start <= datetime.fromisoformat(LIMIT))
        & ((end > datetime.fromisoformat(BEGIN)) | end.is_null()),
        columns=["ticker", "start", "end"],
    )
    return spans(
        (
            r["ticker"],
            r["start"].date().isoformat(),
            r["end"].date().isoformat() if r["end"] else "2022-01-01",
        )
        for r in table.to_pylist()
    )


def axis():
    import exchange_calendars as xc
    import pandas as pd
    from pandas.tseries.holiday import AbstractHolidayCalendar

    with patch.object(
        AbstractHolidayCalendar, "start_date", pd.Timestamp("1959-01-01")
    ):
        x = xc.get_calendar("XNYS", start=BEGIN, end=LIMIT)
    days = x.sessions.strftime("%Y-%m-%d").tolist()
    need(
        days[0] == "1965-01-04" and days[-1] == LIMIT and days == sorted(set(days)),
        "календарь",
    )
    ends = [
        i for i, d in enumerate(days) if i + 1 == len(days) or days[i + 1][:7] != d[:7]
    ]
    need(len(ends) == 684, "месяцы")
    with (PREV / "reference/calendar.csv").open() as file:
        need(
            [r["signal"] for r in csv.DictReader(file)]
            == [days[d] for d in ends[-384:]],
            "календарь R102",
        )
    return days, ends


def archive_days(file):
    import pyarrow.compute as pc
    import pyarrow.dataset as ds

    time = ds.field("date")
    filt = (time >= datetime.fromisoformat(BEGIN)) & (
        time <= datetime.fromisoformat(LIMIT)
    )
    dates = set()
    for b in ds.dataset(str(file), format="parquet").to_batches(
        filter=filt, columns=["date"]
    ):
        dates.update(
            r.date().isoformat() for r in pc.unique(b.column("date")).to_pylist()
        )
    need(dates and min(dates) >= BEGIN and max(dates) <= LIMIT, "даты цен")
    return dates


def emit(target, header, rows):
    with target.open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(header.split())
        writer.writerows(rows)


def collect(intervals, quotes, dest):
    for path, sha in (
        (intervals, DIGEST),
        (quotes, json.loads(lib.META.read_text())["sha256"]),
    ):
        with path.open("rb") as f:
            need(hashlib.file_digest(f, "sha256").hexdigest() == sha, "снимок")
    roster = membership(intervals)
    names = sorted(roster)
    dates, ends = axis()
    stamp = archive_days(quotes)
    own = set(dates)
    mismatch = [(d, int(d in own), int(d in stamp)) for d in sorted(stamp ^ own)]
    prices = lib.read_prices(quotes, dates, names)
    calendar = []

    def snapshots():
        for d in ends:
            rows, _ = lib.snapshot(names, roster, dates, d, prices)
            first = dates[d - 252] if d >= 252 else ""
            calendar.append(
                [
                    dates[d],
                    len(rows) or "",
                    first,
                    int(bool(first) and first >= "1990-01-01"),
                ]
            )
            yield from rows

    dest.mkdir()
    lib.compressed(dest / "series.csv.gz", lib.MASK, snapshots())
    lib.compressed(
        dest / "after.csv.gz",
        lib.LATER,
        (
            r
            for d, t in itertools.pairwise(ends)
            for r in lib.outcomes(names, roster, dates, d, t, prices)
        ),
    )
    emit(dest / "calendar.csv", "signal intervals first253 mask1990", calendar)
    emit(dest / "date_diff.csv", "date xnys in_archive", mismatch)
    print("R103", len(ends), len(names), len(dates), len(mismatch))


if __name__ == "__main__":
    collect(*map(Path, sys.argv[1:]))
