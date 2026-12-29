"""Внутримесячные признаки 284 пропусков. Публикуются только сводные числа."""

import csv
import gzip
import hashlib
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r103"
spec = importlib.util.spec_from_file_location("r103_projection", OLD / "project.py")
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
need = old.need
FIRST = "1996-12-31"
LAST = "2021-11-30"


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def queue():
    keys = {}
    for r in read(OLD / "results/sol_1/output/pool.csv.gz"):
        k = r["signal"], r["series"]
        if FIRST <= k[0] <= LAST:
            need(k not in keys, "повтор пула")
            keys[k] = r["spell"]
    need(len(keys) == 113429, "знаменатель")
    exits = {}
    for r in read(OLD / "results/sol_3/output/exits.csv"):
        k = r["signal"], r["series"]
        if FIRST <= k[0] <= LAST and r["h60"] == "1" and r["close_end"] == "0":
            need(k not in exits and keys[k] == r["spell"], "выход")
            exits[k] = r["close_next"]
    gaps = {}
    for r in read(OLD / "reference/after.csv.gz"):
        k = r["signal"], r["series"]
        if k not in keys:
            continue
        episode = keys.pop(k)
        if r["close_end"] == "0":
            need((k in exits) == (r["member_end"] == "0"), "связь выхода")
            if k in exits:
                need(exits.pop(k) == r["close_next"], "следующая сессия")
            gaps[k] = r | {"spell": episode}
    need(not keys and not exits and len(gaps) == 284, "область")
    return gaps


def flags(sequence):
    need(len(sequence) > 2 and sequence[0] and not sequence[-1], "границы")
    last = max(i for i, v in enumerate(sequence) if v)
    age = len(sequence) - 1 - last
    return {
        "next_missing": int(not sequence[1]),
        "no_later": int(last == 0),
        "interior": sum(not v for v in sequence[1:last]),
        "source_change": int(sequence[last] != sequence[0]),
        "lag": age,
        "lag_bin": "1"
        if age == 1
        else "2-5"
        if age <= 5
        else "6-10"
        if age <= 10
        else ">10",
    }


def exact_windows(gaps, spans, days):
    names = {old.lib.token(name): name for name in spans}
    need(len(names) == len(spans), "однозначность")
    ix = {d: i for i, d in enumerate(days)}
    for (date, series), row in gaps.items():
        name = names[series]
        start = old.lib.membership(spans[name], date)
        need(start and old.lib.token(name + "|" + start) == row["spell"], "период")
        last = row["month_end"]
        need(
            (old.lib.membership(spans[name], last) == start)
            == (row["member_end"] == "1"),
            "состав",
        )
        dates = days[ix[date] : ix[last] + 1]
        need(
            dates[1] == row["next_session"] and FIRST <= date < last <= "2021-12-31",
            "отсечка",
        )
        yield name, dates, row


def observe(file, windows):
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.dataset as ds

    excluded = defaultdict(list)
    for name, start, end in old.lib.excluded():
        excluded[name].append((start, end))
    target = {(s, d) for s, dates, _ in windows for d in dates}
    # Числовые ключи даты и имени для точного фильтра до обращения к ценам
    names = sorted({n for n, _ in target})
    index = {n: i for i, n in enumerate(names)}
    codes = pa.array(names, type=pa.large_string())
    width = len(names)
    wanted = pa.array(
        [
            int(np.datetime64(d, "D").astype("int64")) * width + index[n]
            for n, d in target
        ],
        type=pa.int64(),
    )
    source = ds.dataset(str(file), format="parquet")
    field = ds.field("date")
    filt = (
        (field >= datetime.fromisoformat(FIRST))
        & (field <= datetime(2021, 12, 31))
        & ds.field("ticker").isin(codes)
    )
    vals = {}
    for block in source.to_batches(
        filter=filt,
        columns=["date", "ticker", "close", "source"],
        batch_size=65536,
        use_threads=False,
    ):
        if not len(block):
            continue
        date = block.column("date").to_numpy().astype("datetime64[D]").astype("int64")
        ids = pc.index_in(block.column("ticker"), value_set=codes).to_numpy()
        batch = block.filter(pc.is_in(pa.array(date * width + ids), value_set=wanted))
        for r in batch.to_pylist():
            n = r["ticker"]
            d = r["date"].date().isoformat()
            need((n, d) in target and (n, d) not in vals, "ключ цены")
            c = r["close"]
            good = (
                r["source"]
                and r["source"] != "carried-patch"
                and c is not None
                and np.isfinite(c)
                and c > 0
                and not any(a <= d <= b for a, b in excluded[n])
            )
            vals[n, d] = r["source"] if good else ""
    return vals


def metrics(windows, values):
    totals = defaultdict(Counter)
    hist = defaultdict(Counter)
    for name, dates, r in windows:
        stat = flags([values.get((name, d), "") for d in dates])
        need(stat["next_missing"] == 1 - int(r["close_next"]), "первое закрытие")
        key = r["signal"]
        exit_flag = 1 - int(r["member_end"])
        counts = {
            "missing": 1,
            "exit_missing": exit_flag,
            "next_missing": stat["next_missing"],
            "no_later": stat["no_later"],
            "prior_gaps": int(stat["interior"] > 0),
            "source_change": stat["source_change"],
            "lag_sum": stat["lag"],
        }
        totals[key].update(counts)
        hist[exit_flag, stat["lag_bin"]].update(counts)
    return totals, hist


def collect(intervals, quotes, dest):
    for path, sha in (
        (intervals, old.DIGEST),
        (quotes, json.loads(old.lib.META.read_text())["sha256"]),
    ):
        with path.open("rb") as file:
            need(hashlib.file_digest(file, "sha256").hexdigest() == sha, "снимок")
    old.BEGIN = old.lib.START = "1990-01-01"
    import exchange_calendars as xc

    days = (
        xc.get_calendar("XNYS", start=old.BEGIN, end=old.LIMIT)
        .sessions.strftime("%Y-%m-%d")
        .tolist()
    )
    windows = list(exact_windows(queue(), old.membership(intervals), days))
    totals, hist = metrics(windows, observe(quotes, windows))
    measures = (
        "missing exit_missing next_missing no_later prior_gaps source_change lag_sum"
    )

    def values(counter):
        return [counter[k] for k in measures.split()]

    dates = [
        r["signal"]
        for r in read(OLD / "shared/coverage.csv")
        if FIRST <= r["signal"] <= LAST
    ]
    need(len(dates) == 300 and set(totals).issubset(dates), "календарь")
    dest.mkdir()
    old.emit(
        dest / "monthly.csv",
        "signal " + measures,
        ([d, *values(totals[d])] for d in dates),
    )
    old.emit(
        dest / "lags.csv",
        "exit lag_sessions " + measures,
        (
            [f, b, *values(hist[f, b])]
            for f in (0, 1)
            for b in ("1", "2-5", "6-10", ">10")
        ),
    )


if __name__ == "__main__":
    collect(*map(Path, sys.argv[1:]))
