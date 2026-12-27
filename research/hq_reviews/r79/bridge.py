"""Матрицы отдельного сигнала и количества в прежних книгах без новых решений"""
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha1, sha256
from pathlib import Path
import csv
import importlib.util
import io
import json
import sys

HERE = Path(__file__).resolve().parent
X = HERE.parent
ROOT = X.parents[1]
YEARS = ("2019", "2020", "2021")
BOOKS = "HBM"


def need(condition, *key):
    if not condition:
        raise ValueError(key)


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def sources():
    data = (HERE / "bridge_sources.csv").read_bytes()
    need(sha256(data).hexdigest() == "63f2ebe7c0721432670e985cee7e09fc61e69a36031dbd60662abf7e02b53344",
         "manifest")
    for row in csv.DictReader(io.StringIO(data.decode("ascii"))):
        raw = (ROOT / row["source"]).read_bytes()
        need(sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == row["blob"], row["source"])


def save(path, rows):
    with path.open("x", encoding="ascii", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def matrices(adapter, signal, record):
    ids = record["ids"]
    need(record["signal"] == signal and len(ids) == len(set(ids)) == 16, signal)
    grid = record["ranks"]
    need(len(grid) == 60 and all(len(r) == 16 for r in grid), "size", signal)
    need(all(sorted(c) == list(range(1, 61)) for c in zip(*grid)), "ranks", signal)
    need(record["last_train_exit"] < signal, "time", signal)
    ranks = [[(k - 0.5) / 60 for k in row] for row in grid]
    for method in ("history", "boosted_market"):
        q = record["forecasts"][method]
        need(len(q) == 16 and all(-1 <= a <= b <= c for a, b, c in q), signal, method)
        doc = dict(ids=ids, ranks=ranks, forecasts={method: q})
        for mode in ("once", "separate"):
            values = adapter.matrix(doc, mode)
            yield method, mode, values, adapter.digest(values)


def forecast(dest):
    path = X / "r58/results/astra/adapter.py"
    spec = importlib.util.spec_from_file_location("r58", path)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    records = json.loads((HERE / "signal_link/compatible.json").read_text())
    dates = read(HERE / "decision_dates.csv")
    flags = read(HERE / "signal_link/link.csv")
    need(len(records) == len(dates) == len(flags) == 36, "calendar")
    out, active = [], []
    for year in YEARS:
        scenarios = []
        for date, meta in zip(dates, flags, strict=True):
            if date["year"] != year:
                continue
            t = date["signal"]
            need((meta["year"], meta["signal"], meta["status"]) == (year, t, "COMPATIBLE"), t)
            row = records[t]
            for i, sid in enumerate(row["ids"], 1):
                active.append(dict(year=year, signal=t, ordinal=i, security_id=sid, replaced=meta["replaced"]))
            for method, mode, array, digest in matrices(adapter, t, row):
                out.append(dict(year=year, signal=t, method=method, mode=mode, sha256=digest))
                for i, line in enumerate(array, 1):
                    scenarios.append(dict(signal=t, method=method, mode=mode, scenario=i,
                                          **{"r%02d" % j: v for j, v in enumerate(line, 1)}))
        need(len(scenarios) == 2880, year)
        save(dest / ("returns_" + year + ".csv"), scenarios)
    save(dest / "matrices.csv", out)
    save(dest / "active.csv", active)
    print("MATCH", len(out), "matrices", len(active), "active slots")


def whole(value):
    count = Fraction(value)
    need(count.denominator == 1, "shares")
    return int(count)


def holdings(dest):
    changes, snapshots = defaultdict(Counter), defaultdict(dict)
    observations = read(X / "r70/archive/daily.csv")
    batches = read(X / "r78/shared/batches.csv")
    dates = {(r["year"], r["model"], r["signal"]): r["execution"] for r in batches}
    need(len(batches) == len(dates) == 108, "batches")
    fills = read(X / "r70/results/sol_4/output/execution.csv")
    count = 0
    for r in fills:
        year, model = r["year"], r["model"]
        need(dates[year, model, r["signal"]] == r["execution"], "execution")
        if r["outcome"] == "FILLED":
            q = whole(r["filled"])
            need(r["fill_record"] == "PRESENT" and q and (q > 0) == (r["side"] == "BUY"), "fill")
            changes[year, model, r["execution"]][r["security_id"]] += q
            count += 1
        else:
            need(r["fill_record"] != "PRESENT", "unmatched")
    need((count, len(fills) - count) == (1387, 25), "coverage")
    for r in read(X / "r70/archive/positions.csv"):
        key = r["year"], r["model"], r["signal"]
        sid = r["security_id"]
        need(key in dates and sid not in snapshots[key], "key", key)
        q = whole(r["position"])
        need(q >= 0, "position", key)
        snapshots[key][sid] = q
    controls, rows = [], []
    checked, applied = set(), set()
    for year in YEARS:
        books = {}
        for m in BOOKS:
            items = [r for r in observations if r["year"] == year and r["model"] == m]
            books[m] = {r["date"]: r for r in items}
            need(len(items) == len(books[m]), "days", year, m)
        days = sorted(books["H"])
        need(len(days) == (254 if year == "2020" else 253)
             and all(sorted(b) == days for b in books.values()), "calendar", year)
        lots = {m: Counter() for m in BOOKS}
        for day in days:
            before = {m: q.copy() for m, q in lots.items()}
            for m, current in lots.items():
                key = year, m, day
                if key in changes:
                    current.update(changes[key])
                    applied.add(key)
                need(all(q >= 0 for q in current.values()), "short", key)
                observed = whole(books[m][day]["position_count"])
                need(len(+current) == observed, "count", key)
                if key in dates:
                    need(+current == +Counter(snapshots[key]), "positions", key)
                    checked.add(key)
                controls.append(dict(year=year, date=day, model=m, positions=observed,
                                     signal=int(key in dates), has_fills=int(key in changes)))
            codes = sorted({s for book in (before, lots) for q in book.values() for s in +q})
            for sid in codes:
                row = dict(year=year, date=day, security_id=sid)
                for m in BOOKS:
                    row["pre_" + m] = before[m][sid]
                    row["post_" + m] = lots[m][sid]
                rows.append(row)
    need(checked == set(dates) and applied == set(changes), "snapshots")
    need(len(controls) == len(observations) == 2280, "length")
    save(dest / "holdings.csv", rows)
    save(dest / "sessions.csv", controls)
    print("MATCH", len(controls), "days", len(checked), "signals", len(rows), "positions")


def build(dest):
    sources()
    dest.mkdir()
    forecast(dest)
    holdings(dest)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
