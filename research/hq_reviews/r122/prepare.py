"""Опубликованные строки R70 и их номера выпусков в R117"""

import csv
import gzip
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import groupby
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent


def get(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def put(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def select(r, columns):
    return {col: r[col] for col in columns.split()}


def same(a, b):
    if a != b:
        raise ValueError("STOP Несогласованные проекции R70 и R117")


def pair(source, public, ids, reverse):
    for row, projected in zip(source, public, strict=True):
        if "issue" in projected:
            key, label = row["security_id"], projected["issue"]
            same(ids.setdefault(key, label), label)
            same(reverse.setdefault(label, key), key)
        same(
            {k: row[k] for k in projected if k != "issue"},
            {k: v for k, v in projected.items() if k != "issue"},
        )
        yield {
            **projected,
            **{
                k: v
                for k, v in row.items()
                if k not in projected and k != "security_id"
            },
        }


def key(r):
    return r["issue"], r["date"]


def exact(value):
    return None if value in ("", "UNKNOWN") else Fraction(value)


def unique(rows):
    by_key = {key(r): r for r in rows}
    same(len(by_key), len(rows))
    return by_key


def market(folder, issues, dates):
    base = HQ / "r116"

    def source(name):
        with gzip.open(
            base / "shared" / (name + ".csv.gz"), "rt", encoding="utf-8", newline=""
        ) as src:
            for r in csv.DictReader(src):
                if r["date"] in dates and r["issue"] in issues:
                    same(r["signal"] <= r["date"], True)
                    yield r

    material = unique(get(base / "acceptance/output/material.csv"))
    patch = unique(get(base / "shared/overlay.csv"))
    gaps = {
        (r["issue"], r["first_unknown"])
        for r in get(base / "acceptance/output/unit_gaps.csv")
    }
    events = {}
    for r in source("events"):
        k = key(r), r["kind"]
        fields = select(r, "kind status cash due fix fix_due")
        same(events.setdefault(k, fields), fields)
    prices = []
    actions = []
    roots = set()
    for k, batch in groupby(source("paths"), key):
        i, d = k
        paths = sorted(batch, key=lambda r: r["signal"])
        same(len(paths), len({r["signal"] for r in paths}))
        quote = patch[k]["main"] if k in patch else paths[0]["old"]
        reason = patch[k]["reason"] if k in patch else "PATH"
        m = material.get(k)
        if m:
            same(
                (exact(m["main"]), m["reason"], int(m["paths"])),
                (exact(quote), reason, len(paths)),
            )
            if m["first_unknown"]:
                roots.add((i, m["first_unknown"]))
        e = events.pop((k, "dividends"), None)
        s = events.pop((k, "splits"), None)
        if e or s:
            same(bool(m), True)
        split = m["split"] if m else "1"
        same(bool(s), split != "1")
        rate = m["rate"] if m else ""
        same(bool(e), bool(rate))
        prices.append(
            {"issue": i, "date": d, "main": quote or "UNKNOWN", "reason": reason}
        )
        actions.append(
            {
                "issue": i,
                "date": d,
                "split": split,
                "unit_status": s["status"] if s else "",
                "rate": rate,
                "due": m["due"] if e else "",
                "cash_status": e["status"] if e else "",
                "corrected": int(bool(e and e["fix"])),
            }
        )
    same(events, {})
    same(roots <= gaps, True)
    unique(prices)
    put(folder, "marks", prices)
    put(folder, "actions", actions)


def book(r):
    return r["year"], r["model"]


def day(r):
    return (*book(r), r["date"])


def fixture(calendar, fills):
    """Вход для изолированных авторских примеров, только арифметика сделок"""
    moves = defaultdict(list)
    for r in fills:
        moves[day(r)].append(r)
    balance = defaultdict(Counter)
    for c in calendar:
        quantities = balance[book(c)]
        before = quantities.copy()
        for f in moves.pop(day(c), []):
            quantities[f["issue"]] += int(f["qty"])
        for i in sorted(before.keys() | quantities.keys(), key=int):
            if before[i] or quantities[i]:
                yield dict(**c, issue=i, prior=before[i], closing=quantities[i])
    same(moves, {})


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=False)
    ids, reverse, data = {}, {}, {}
    for table, n in [
        ("daily", 2280),
        ("signals", 108),
        ("positions", 1010),
        ("orders", 1412),
        ("fills", 1387),
    ]:
        src = get(HQ / "r70/archive" / (table + ".csv"))
        exported = get(HQ / "r117/shared" / ("r70_" + table + ".csv"))
        data[table] = list(pair(src, exported, ids, reverse))
        same(len(data[table]), n)
    dates = defaultdict(list)
    fields = "year model date"
    calendar = [select(d, fields) for d in data["daily"]]
    for c in calendar:
        dates[book(c)].append(c["date"])
    same(len(dates), 9)
    for series in dates.values():
        same(series, sorted(set(series)))
    put(folder, "calendar", calendar)
    put(
        folder,
        "accounts",
        [
            select(
                r,
                fields
                + " settled_cash_usd unsettled_sales_usd dividend_receivables_usd",
            )
            for r in data["daily"]
        ],
    )
    put(
        folder,
        "controls",
        [
            select(r, fields + " marked_positions_usd nav_usd position_count")
            for r in data["daily"]
        ],
    )
    put(folder, "signals", [select(r, "year model signal") for r in data["signals"]])
    put(
        folder,
        "positions",
        [select(r, "year model signal issue position") for r in data["positions"]],
    )
    packets = [
        select(r, fields + " lines") for r in get(HQ / "r70/archive/packets.csv")
    ]
    same(len(packets), 108)
    same(
        {day(r): int(r["lines"]) for r in packets},
        Counter(day(r) for r in data["orders"]),
    )
    put(folder, "packets", packets)
    cols = fields + " ordinal issue"
    orders = [
        dict(**select(r, cols), qty=r["field_2"], limit=r["field_3"])
        for r in data["orders"]
    ]
    fills = [
        dict(**select(r, cols), qty=r["field_3"], price=r["field_4"], fee=r["field_5"])
        for r in data["fills"]
    ]
    put(folder, "orders", orders)
    put(folder, "fills", fills)
    put(folder, "fixture", list(fixture(calendar, fills)))
    market(folder, set(reverse), {r["date"] for r in calendar})


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
