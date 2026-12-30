"""Подготовить проекции R127 из разрешенных версий разработки"""

import argparse
import hashlib
import sys
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DATA = REPO / "research/data_foundation"
sys.path.insert(0, str(HERE.parent))
from r124.prepare import save, store
from r125.acceptance import outcomes
from r125.january import series
from r126.results.sol_4.api import changes
from r127 import feed

old = feed.previous
tape = feed.tape
dates = feed.dates()
sessions = feed.sessions()
pos = {d: i for i, d in enumerate(sessions)}
counts = {d: {"day": d} for d in dates}


def check(ok, why):
    if not ok:
        raise ValueError(why)


def verify(manifest, root):
    for line in manifest.read_text().splitlines():
        digest, name = line.split()
        with (root / name).open("rb") as f:
            check(hashlib.file_digest(f, "sha256").hexdigest() == digest, name)


def read(name, cols, *timestamps):
    filters = [(k, "<=", pd.Timestamp(feed.END)) for k in timestamps]
    return pq.read_table(
        DATA / (name + ".parquet"), columns=cols.split(), filters=filters
    ).to_pandas()


def iso(day):
    return day.date().isoformat()


def block(d, rows):
    return {"day": d, "rows": rows}


def adjusted(root):
    stamps = read(
        "s02/admissions", "signal_date signal_at_utc", "signal_date"
    ).drop_duplicates()
    check(
        stamps.signal_date.is_unique and stamps.signal_at_utc.notna().all(),
        "Дата сигнала S02",
    )
    cutoff = {iso(d): t for d, t in stamps.itertuples(index=False, name=None)}
    panel = read(
        "s02_daily/development_warmup_closes",
        "session_date provider_ticker adjusted_close_archive source assumed_available_at_utc",
        "session_date",
    )
    check(not panel.duplicated(["provider_ticker", "session_date"]).any(), "Дубли S02")
    check(panel.session_date.isin(pd.to_datetime(sessions)).all(), "Календарь S02")
    symbols, labels = pd.factorize(panel.provider_ticker)
    check((symbols >= 0).all(), "Неизвестный ключ S02")
    grid = np.full((len(sessions), len(labels)), -1, dtype=np.int32)
    grid[pd.to_datetime(sessions).get_indexer(panel.session_date), symbols] = np.arange(
        len(panel)
    )
    close = panel.adjusted_close_archive.to_numpy()
    provider = panel.source.to_numpy()
    when = panel.assumed_available_at_utc.array
    column = {k: i for i, k in enumerate(labels)}
    start = None
    for fr in old.frames(feed.END, root, include=("funds",)):
        d = fr["day"]
        rows = []
        for r in fr["funds"]:
            check(
                start and d in cutoff and r["first_session"] <= start,
                "Недостаточное окно " + d,
            )
            j = column[r["provider_ticker"]]
            bars = []
            for i in range(pos[start], pos[d] + 1):
                ix = grid[i, j]
                if ix == -1:
                    bars.append(None)
                    continue
                value, name, stamp = close[ix], provider[ix], when[ix]
                valid = (
                    pd.notna(value)
                    and 0 < float(value) < float("inf")
                    and pd.notna(name)
                    and pd.notna(stamp)
                )
                bars.append(
                    [float(value), str(name), bool(stamp <= cutoff[d])]
                    if valid
                    else None
                )
            rows.append([r["security_id"], r["ticker"], r["provider_ticker"], bars])
        counts[d].update(
            adjusted=len(rows),
            bars=sum(len(r[-1]) for r in rows),
            missing_bars=sum(r[-1].count(None) for r in rows),
        )
        yield block(d, rows)
        start = d


def clean(val):
    if pd.isna(val):
        return None
    return val.item() if hasattr(val, "item") else val


def nominal():
    pending = defaultdict(list)
    for name, kind, fields in [
        ("scheduled_close_candidates", "entry", "event_status"),
        (
            "development_daily_paths",
            "path",
            "share_factor_from_anchor basis_failure cash_failure",
        ),
    ]:
        table = read(
            "s04/" + name,
            "signal_date security_id date nominal_close_candidate_usd quote_status "
            + fields,
            "signal_date",
            "date",
        )
        check(
            not table.duplicated(["signal_date", "security_id", "date"]).any(),
            "Дубль S04 " + kind,
        )
        for anchor, key, day, value, status, *extra in table.itertuples(
            index=False, name=None
        ):
            s, d = iso(anchor), iso(day)
            check(s in counts and d in pos and s < d, "Ключ S04 " + s + "/" + d)
            month = dates[bisect_left(dates, d)]
            fields = extra + [None] * 3 if kind == "entry" else [None] + extra
            pending[month].append(
                [s, key, d, kind, *map(clean, (value, status, *fields))]
            )
    for d in dates:
        rows = sorted(pending[d], key=lambda r: (r[2], r[1], r[0], r[3]))
        entry = sum(r[3] == "entry" for r in rows)
        counts[d].update(entry=entry, path=len(rows) - entry)
        yield block(d, rows)


def history(root):
    controls = {
        r["end"]: r
        for r in tape.read(HERE.parent / "r125/acceptance/output/months.csv")
    }
    early = {
        r["end"]: r for r in tape.read(HERE.parent / "r126/acceptance/output/early.csv")
    }
    outcomes.check_index(root / "r125")
    pairs = iter(outcomes.pairs.blocks(feed.LAST, root / "r125"))
    first = iter(series.monthly(series.sessions()))
    prev = None
    for fr in old.frames(feed.END, root / "r126", include=("prices",)):
        d = fr["day"]
        rows = []
        if d in controls:
            s, e, raw, events = next(pairs)
            check((s, e) == (prev["day"], d), "Интервал R125 " + d)
            v = outcomes.evaluate(s, e, raw, events)
            early_values = {}
            if d in early:
                a, b, early_values = next(first)
                check((a, b) == (s, e), "Ранний расчет " + d)
            recent = changes(prev, fr, sessions[: pos[d] + 1])
            check(recent.keys() == v["rows"].keys(), "Состав " + d)
            check(
                recent.keys() == {r["ticker"] for r in prev["base"]}, "Левый край " + s
            )
            for t, row in v["rows"].items():
                est = {"snapshot": v["snapshot"][t], "s03": v["s03"][t], **recent[t]}
                if d in early:
                    check(early_values[t]["s03"] == est["s03"], "S03 " + d)
                for k in series.NAMES:
                    est[k] = (
                        early_values[t][k]
                        if d in early
                        else series.missing("OUT_OF_SCOPE")
                    )
                rows.append(
                    [
                        t,
                        s,
                        e,
                        row["crossing"],
                        row["end_status"],
                        row["start_seen"],
                        row["left"],
                        row["right"],
                        est,
                    ]
                )
            check(len(rows) == int(controls[d]["members"]), "Участники " + d)
            for k in ("snapshot", "s03"):
                check(
                    sum(r[-1][k]["value"] is not None for r in rows)
                    == int(controls[d][k]),
                    k + " " + d,
                )
        versions = {
            k: sum(r[-1][k]["value"] is not None for r in rows) for k in feed.NAMES
        }
        known = sum(any(v["value"] is not None for v in r[-1].values()) for r in rows)
        if d in early:
            check(known == int(early[d]["after"]), "Прежнее покрытие " + d)
        counts[d].update(
            members=len(rows), **versions, any_version=known, neither=len(rows) - known
        )
        yield block(d, rows)
        prev = fr
    check(
        next(pairs, None) is None
        and next(first, None) is None
        and len(controls) == 359
        and len(early) == 38,
        "Полнота истории",
    )


def run(public, private):
    verify(HERE / "sources.sha256", REPO)
    for k in ("r125", "r126"):
        verify(HERE.parent / k / "local.sha256", private.parent / k)
    public.mkdir(exist_ok=False)
    private.mkdir(exist_ok=False)
    store(private, "adjusted", adjusted(private.parent / "r126"))
    store(private, "nominal", nominal())
    store(private, "history", history(private.parent))
    save(public / "months.csv", list(counts.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public", type=Path)
    parser.add_argument("private", type=Path)
    args = parser.parse_args()
    run(args.public, args.private)
