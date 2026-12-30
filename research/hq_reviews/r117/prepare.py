"""Сохраненные состояния и независимое покрытие по ключу выпуска и даты"""

import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import groupby
from pathlib import Path

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
OLD = HQ / "r116"
END = "2021-12-31"


def rows(f):
    with (gzip.open if f.suffix == ".gz" else open)(
        f, "rt", encoding="utf-8", newline=""
    ) as s:
        for x in csv.DictReader(s, strict=True):
            if None in x or None in x.values():
                raise ValueError(f.name)
            yield x


def write(dest, name, data, fields):
    with (dest / (name + ".csv")).open("w", encoding="utf-8", newline="") as s:
        w = csv.DictWriter(s, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(data)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def key(x):
    return x["issue"], x["date"]


def one(table):
    out = {}
    for x in table:
        k = key(x)
        require(k not in out, "повтор даты выпуска")
        out[k] = x
    return out


def number(x):
    return None if x in ("", "UNKNOWN") else Fraction(x)


def base(dest):
    full = pq.read_table(
        HQ.parent / "data_foundation/s04/development_daily_paths.parquet",
        columns=["security_id"],
        use_threads=False,
    ).column(0)
    identity = sorted(set(full.to_pylist()))
    require(len(identity) == 423, "состав S04")
    names = {code: str(i) for i, code in enumerate(identity, 1)}
    window = {
        "r68": {
            "lots": "model date security_id prior current prior_cents close_cents",
            "accounts": "model date stock_micro rights_micro earned_micro paid_micro nav_micro",
            "batches": "model signal execution lines",
            "orders": "model signal execution security_id held sent filled limit_cents close_cents required_exit",
            "dividends": "model date kind security_id prior origin planned amount_micro",
        },
        "r70": {
            "positions": "year model signal security_id position",
            "signals": "year model signal",
            "orders": "year model date ordinal security_id field_2 field_3",
            "fills": "year model date ordinal security_id field_3 field_4",
            "daily": "year model date position_count",
        },
    }
    groups = {}
    for version, tables in window.items():
        folder = HQ / version / ("shared" if version == "r68" else "archive")
        for table, cols in tables.items():
            short = version + "_" + table
            data = []
            for row in rows(folder / (table + ".csv")):
                result = {}
                for field in cols.split():
                    v = row[field]
                    if field in ("date", "signal", "execution", "origin"):
                        require(v <= END and v >= "2018-01-01", "границы")
                    if field == "security_id":
                        require(v in names, "выпуск вне S04")
                        result["issue"] = names[v]
                    else:
                        result[field] = v
                data.append(result)
            require(data, "пустая таблица")
            groups[short] = data
            write(dest, short, data, list(data[0]))
    return groups


def needs(groups):
    wanted = set()
    for r in groups["r68_lots"]:
        wanted.add(key(r))
    for r in groups["r68_dividends"]:
        wanted.add((r["issue"], r["origin"]))
    for r in groups["r68_orders"]:
        wanted.update((r["issue"], r[d]) for d in ("signal", "execution"))
    dates = defaultdict(list)
    for r in groups["r70_daily"]:
        dates[r["year"], r["model"]].append(r["date"])
    adjacent = {}
    for book, v in dates.items():
        require(len(set(v)) == len(v), "календарь")
        v = sorted(v)
        adjacent.update({(*book, d): z for d, z in zip(v, v[1:])})
    for r in groups["r70_positions"]:
        wanted.add((r["issue"], r["signal"]))
    for r in groups["r70_orders"]:
        wanted.add(key(r))
        next_day = adjacent.get((r["year"], r["model"], r["date"]))
        if next_day:
            wanted.add((r["issue"], next_day))
    for r in groups["r70_fills"]:
        wanted.add(key(r))
    return wanted


def context(wanted, dest):
    old = OLD / "shared"
    material = one(rows(OLD / "acceptance/output/material.csv"))
    patch = one(rows(old / "overlay.csv"))
    gaps = defaultdict(Counter)
    changes = set()
    for e in rows(old / "events.csv.gz"):
        if e["fix"]:
            changes.add(key(e))
    keep = {}
    agenda = []
    prior = {}
    last = None
    day = 0
    headers = [
        "issue",
        "date",
        "paths",
        "reason",
        "old_1",
        "old_2",
        "main",
        "cta_first",
        "segment_start",
        "first_unknown",
        "split",
        "after",
        "rate",
        "due",
        "corrected",
    ]
    for k, batch in groupby(rows(old / "paths.csv.gz"), key):
        i, d = k
        r = sorted(batch, key=lambda v: v["signal"])
        if d != last:
            day += 1
            last = d
        if i not in prior or prior[i][0] + 1 != day:
            segment, root, scale = d, "", F1
        else:
            _, segment, root, scale = prior[i]
        m = material.get(k)
        if m:
            require(
                number(m["before"]) == scale and int(m["paths"]) == len(r),
                "связь единиц",
            )
            scale = number(m["after"])
            root = m["first_unknown"]
        prior[i] = day, segment, root, scale
        if root:
            gaps[i, root]["sessions"] += 1
        if not (k in wanted or k in patch or root or k in changes):
            continue
        reason = patch[k]["reason"] if k in patch else "PATH"
        mark = patch[k]["main"] if k in patch else r[0]["old"]
        other = patch[k]["cta_first"] if k in patch else r[0]["old"]
        if m:
            require(
                number(m["main"]) == number(mark)
                and number(m["cta_first"]) == number(other)
                and m["reason"] == reason,
                "связь цен",
            )
        require(bool(root) == (scale is None), "разрыв количества")
        if root and mark:
            gaps[i, root]["priced"] += 1
        record = dict(
            zip(
                headers,
                [
                    i,
                    d,
                    len(r),
                    reason,
                    r[0]["old"],
                    r[1]["old"] if len(r) > 1 else "",
                    mark,
                    other,
                    segment,
                    root,
                    m["split"] if m else "1",
                    scale if scale is not None else "UNKNOWN",
                    m["rate"] if m else "",
                    m["due"] if m else "",
                    int(k in changes),
                ],
                strict=True,
            )
        )
        if k in wanted:
            keep[k] = record
        if not mark or root or k in changes:
            agenda.append(record)
    expected = {
        (x["issue"], x["first_unknown"]): (int(x["sessions"]), int(x["priced"]))
        for x in rows(OLD / "acceptance/output/unit_gaps.csv")
    }
    require(
        {k: (c["sessions"], c["priced"]) for k, c in gaps.items()} == expected,
        "число сессий в участках",
    )
    for i, d in wanted - set(keep):
        keep[i, d] = dict.fromkeys(headers, "") | {
            "issue": i,
            "date": d,
            "paths": 0,
            "reason": "OUTSIDE",
        }

    def order(x):
        return x["date"], int(x["issue"])

    write(dest, "session", sorted(keep.values(), key=order), headers)
    write(dest, "obstacles", sorted(agenda, key=order), headers)
    return {
        "unique_lookup_keys": len(wanted),
        "lookup_reasons": Counter(row["reason"] for row in keep.values()),
        "obstacles_or_corrections": len(agenda),
        "unit_roots": len(gaps),
        "corrections": len(changes),
    }


F1 = Fraction(1)


def run(dest):
    dest.mkdir(parents=True, exist_ok=True)
    inputs = base(dest)
    stats = context(needs(inputs), dest)
    stats["tables"] = {s: len(t) for s, t in inputs.items()}
    (dest / "scope.json").write_text(
        json.dumps(stats, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
