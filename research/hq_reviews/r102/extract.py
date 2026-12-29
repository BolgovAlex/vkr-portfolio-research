"""Закрытая подготовка. В публичной проекции только ключи, группы и признаки покрытия"""

import csv
import gzip
import hashlib
import io
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INTERVALS = ROOT / "data/snapshot/sp500_intervals_received.csv"
GAPS = ROOT / "research/data_coverage_1990"
META = ROOT / "research/mop_dynamic_policy/transfer_feature_identity_2019/snapshot.json"
START = "1990-01-01"
STOP = "2021-12-31"
CONFLICT = {"UAWGQ-200303"}
MASK = "signal series spell history_close history_adj history_bars sources253 conflict mom21_group mom252_group vol63_group"
LATER = "signal series next_session month_end close_next close_end adj_end same_source_end member_end"


def need(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def token(label):
    return hashlib.sha256(label.encode("utf-8")).hexdigest()[:16]


def intervals(file):
    seen = defaultdict(list)
    for r in csv.DictReader(file):
        start, end = r["start_date"], r["end_date"] or "9999-12-31"
        if start > STOP or end <= START:
            continue
        name = r["ticker"]
        need(start and end > start and name, "интервал")
        seen[name].append((start, min(end, "2022-01-01")))
    for name, spells in seen.items():
        spells.sort()
        need(all(p[1] <= q[0] for p, q in zip(spells, spells[1:])), "пересечение интервалов")
    need(seen and len(set(map(token, seen))) == len(seen), "обозначения")
    return dict(seen)


def membership(spells, d):
    for start, end in spells:
        if start <= d < end:
            return start
    return None


def excluded():
    with gzip.open(GAPS / "gap_intervals.csv.gz", "rt", encoding="utf-8") as file:
        for r in csv.DictReader(file):
            if (
                r["first_session"] <= STOP
                and r["last_session"] >= START
                and r["status"] == "non_trade_flag"
            ):
                yield r["archive_ticker"], max(START, r["first_session"]), min(STOP, r["last_session"])
    with (GAPS / "inactive_keys.csv").open(encoding="utf-8") as file:
        for r in csv.DictReader(file):
            if START <= r["date"] <= STOP and r["ordinary_bar_admitted"] == "False":
                yield r["archive_ticker"], r["date"], r["date"]


def quantiles(values):
    seq = sorted((v, i) for i, v in enumerate(values) if v is not None)
    a = [None] * len(values)
    i = 0
    while i < len(seq):
        j = i + 1
        while j < len(seq) and seq[j][0] == seq[i][0]:
            j += 1
        q = 1 + 5 * (i + j) // (2 * len(seq))
        for _, k in seq[i:j]:
            a[k] = q
        i = j
    return a


def read_prices(path, days, names):
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.dataset as ds

    dates = np.asarray(days, dtype="datetime64[D]")
    dims = len(names), len(days)
    close = np.zeros(dims, dtype=bool)
    adj = np.full(dims, np.nan)
    bars = np.zeros(dims, dtype=bool)
    sid = np.zeros(dims, dtype="int16")
    blocked = np.zeros(dims, dtype=bool)
    ix = {t: j for j, t in enumerate(names)}
    for t, lo, hi in excluded():
        if t in ix:
            blocked[
                ix[t],
                np.searchsorted(dates, np.datetime64(lo)) : np.searchsorted(
                    dates, np.datetime64(hi), side="right"
                ),
            ] = True
    sources = {}
    labels = pa.array(names, type=pa.large_string())
    selector = (ds.field("date") >= datetime.fromisoformat(START)) & (
        ds.field("date") <= datetime.fromisoformat(STOP)
    )
    src = ds.dataset(str(path), format="parquet")
    columns = "date ticker open high low close volume adj_close source".split()
    for b in src.to_batches(
        filter=selector, columns=columns, batch_size=65536, use_threads=False, batch_readahead=1
    ):
        if not len(b):
            continue
        dates_b = b.column("date").to_numpy(zero_copy_only=False).astype("datetime64[D]")
        need(dates_b.min() >= np.datetime64(START) and dates_b.max() <= np.datetime64(STOP), "период")
        key = pc.fill_null(pc.index_in(b.column("ticker"), value_set=labels), -1).to_numpy()
        ds_ix = np.searchsorted(dates, dates_b)
        mask = (key >= 0) & (ds_ix < len(days)) & (dates_b == dates[ds_ix.clip(max=len(days) - 1)])
        if not mask.any():
            continue
        i = key[mask].astype("int64")
        j = ds_ix[mask]
        need(not sid[i, j].any() and len(np.unique(i * len(days) + j)) == len(i), "повтор цены")
        codes = pc.dictionary_encode(pc.fill_null(b.column("source"), ""))
        cats = np.array([sources.setdefault(k, len(sources) + 1) for k in codes.dictionary.to_pylist()])
        s = cats[codes.indices.to_numpy()[mask]]
        sid[i, j] = s
        ok = ~blocked[i, j] & (s != sources.get("carried-patch", -1)) & (s != sources.get("", -1))
        o, h, l, c, v, a = (
            b.column(k).to_numpy(zero_copy_only=False)[mask]
            for k in "open high low close volume adj_close".split()
        )
        good = ok & np.isfinite(c) & (c > 0)
        close[i, j] = good
        adj[i, j] = np.where(good & np.isfinite(a) & (a > 0), a, np.nan)
        bars[i, j] = (
            good
            & np.isfinite(h)
            & np.isfinite(l)
            & np.isfinite(o)
            & np.isfinite(v)
            & (v > 0)
            & (l > 0)
            & (l <= o)
            & (l <= c)
            & (o <= h)
            & (c <= h)
        )
    return close, adj, bars, sid


def run_length(x):
    import numpy as np

    return np.where(x[:, ::-1].all(axis=1), x.shape[1], (~x[:, ::-1]).argmax(axis=1))


def snapshot(names, roster, days, d, prices):
    import numpy as np

    close, adj, bars, src = prices
    dt = days[d]
    pairs = [(i, membership(roster[t], dt)) for i, t in enumerate(names)]
    pairs = [(i, t) for i, t in pairs if t]
    if not pairs:
        return [], []
    take = np.array([i for i, t in pairs])
    w = slice(max(0, d - 252), d + 1)
    x = adj[take, w]
    count = run_length(close[take, w])
    adjusted = run_length(np.isfinite(x))
    candles = run_length(bars[take, w])
    raw = []
    rows = []
    for k, (i, start) in enumerate(pairs):
        series = token(names[i])
        spell = token(names[i] + "|" + start)
        conflict = int(names[i] in CONFLICT)
        days_ok = int(adjusted[k])
        a = x[k]
        values = [a[-1] / a[-h - 1] - 1 if days_ok > h and not conflict else None for h in (21, 252)]
        values.append(np.std(a[-63:] / a[-64:-1] - 1, ddof=1) if days_ok >= 64 and not conflict else None)
        need(all(v is None or np.isfinite(v) for v in values), "признак")
        vendors = set(src[i, w])
        vendors.discard(0)
        rows.append([dt, series, spell, int(count[k]), days_ok, int(candles[k]), len(vendors), conflict])
        raw.append([dt, series, *values])
    for col in (2, 3, 4):
        for row, group in zip(rows, quantiles([r[col] for r in raw])):
            row.append(group)
    return rows, raw


def outcomes(names, roster, days, d, t, prices):
    import numpy as np

    close, adj, _, src = prices
    need(d < t and t < len(days), "граница маркировки")
    for i, name in enumerate(names):
        start = membership(roster[name], days[d])
        if not start:
            continue
        yield [
            days[d],
            token(name),
            days[d + 1],
            days[t],
            int(close[i, d + 1]),
            int(close[i, t]),
            int(np.isfinite(adj[i, t])),
            int(src[i, d] == src[i, t] and src[i, t] != 0),
            int(membership(roster[name], days[t]) == start),
        ]


def compressed(path, header, rows):
    with (
        path.open("xb") as file,
        gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0, compresslevel=6) as out,
        io.TextIOWrapper(out, encoding="utf-8", newline="") as stream,
    ):
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header.split())
        writer.writerows(rows)


def collect(path, dest, cache):
    import exchange_calendars as xc

    need(not cache.resolve().is_relative_to(ROOT), "частные признаки вне Git")
    metadata = json.loads(META.read_text())
    with path.open("rb") as file:
        need(hashlib.file_digest(file, "sha256").hexdigest() == metadata["sha256"], "версия Johnbrick")
    cal = xc.get_calendar("XNYS", start=START, end=STOP)
    days = cal.sessions.strftime("%Y-%m-%d").tolist()
    ends = [i for i, d in enumerate(days) if i + 1 == len(days) or days[i + 1][:7] != d[:7]]
    need(len(ends) == 384 and days[-1] == STOP, "даты")
    with INTERVALS.open(encoding="utf-8-sig") as file:
        roster = intervals(file)
    names = sorted(roster)
    prices = read_prices(path, days, names)
    signals, private, later, calendar = [], [], [], []
    for k, d in enumerate(ends):
        rows, values = snapshot(names, roster, days, d, prices)
        calendar.append([days[d], len(rows) or None])
        signals.extend(rows)
        private.extend(values)
    for d, t in zip(ends, ends[1:]):
        later.extend(outcomes(names, roster, days, d, t, prices))
    cache.mkdir()
    dest.mkdir()
    compressed(cache / "local_features.csv.gz", "signal series mom21 mom252 vol63", private)
    compressed(dest / "series.csv.gz", MASK, signals)
    compressed(dest / "after.csv.gz", LATER, later)
    with (dest / "calendar.csv").open("x", encoding="utf-8", newline="") as file:
        csv.writer(file, lineterminator="\n").writerows([["signal", "intervals"], *calendar])
    print("R102", len(ends), len(signals), len(later), len(names))


if __name__ == "__main__":
    collect(*map(Path, sys.argv[1:]))
