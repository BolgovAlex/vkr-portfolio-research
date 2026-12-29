"""Публичный повтор R102 по двум раздельным проекциям"""

import csv
import gzip
import hashlib
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REF = HERE / "reference"
GROUPS = ("mom21_group", "mom252_group", "vol63_group")


def need(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def rows(p):
    with (gzip.open if p.suffix == ".gz" else open)(p, "rt", encoding="utf-8", newline="") as file:
        yield from csv.DictReader(file)


def inspect(r):
    need(all(re.fullmatch(r"[a-f0-9]{16}", r[k]) for k in ("series", "spell")), "ключ")
    close, adj, bars = [int(r[k]) for k in ("history_close", "history_adj", "history_bars")]
    need(0 <= max(adj, bars) <= close <= 253 and min(adj, bars) >= 0, "история")
    need(r["conflict"] in {"0", "1"} and 0 <= int(r["sources253"]) <= 253, "статус")
    for col, d in zip(GROUPS, [22, 253, 64]):
        need(r[col] in set("12345") if adj >= d and r["conflict"] == "0" else r[col] == "", col)
    return (close >= 253, adj >= 253, bars >= 253, r["conflict"] == "1")


def counts(calendar, signals, later):
    dates = {}
    for i, r in enumerate(calendar):
        d = r["signal"]
        need(d[:7] == f"{1990 + i // 12}-{i % 12 + 1:02}" and d <= "2021-12-31", "месяц")
        dates[d] = int(r["intervals"]) if r["intervals"] else None
    need(len(dates) == 384, "календарь")
    levels = {d: Counter() for d in dates}
    keys = set()
    for r in signals:
        d = r["signal"]
        k = d, r["series"]
        need(d in dates and k not in keys, k)
        keys.add(k)
        stats = levels[d]
        stats["n"] += 1
        for field, v in zip(("close", "adj", "bar", "conflict"), inspect(r)):
            stats[field] += v
    follow = dict(zip(list(dates)[:-1], list(dates)[1:]))
    unmatched = {k for k in keys if k[0] in follow}
    for r in later:
        d = r["signal"]
        k = d, r["series"]
        need(k in unmatched and d < r["next_session"] <= r["month_end"] == follow[d], k)
        unmatched.remove(k)
        for col in ("close_next", "close_end", "adj_end", "same_source_end", "member_end"):
            need(r[col] in {"0", "1"}, k)
        need(r["adj_end"] <= r["close_end"], k)
        levels[d]["next"] += int(r["close_next"])
        levels[d]["end"] += int(r["close_end"])
    need(not unmatched, "отсутствует последующий ключ")
    for d, n in dates.items():
        stats = levels[d]
        need(stats["n"] == (n or 0), d)
        meta = "START" if d[:7] < "1996-12" else "END" if d[:7] == "2021-12" else "DECISION"
        yield [
            d,
            meta,
            n,
            *[stats[k] if n else None for k in ("close", "adj", "bar", "conflict")],
            *[stats[k] if n and d in follow else None for k in ("next", "end")],
        ]


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        need(hashlib.sha256((HERE.parents[2] / name).read_bytes()).hexdigest() == sha, name)
    table = list(counts(*(rows(REF / n) for n in ["calendar.csv", "series.csv.gz", "after.csv.gz"])))
    block = [r for r in table if r[1] == "DECISION"]
    need(len(block) == 300 and all(r[2] for r in block), "300 сигналов")
    dest.mkdir()
    with (dest / "coverage.csv").open("x", encoding="utf-8", newline="") as file:
        w = csv.writer(file, lineterminator="\n")
        w.writerow(
            "signal phase intervals close253 adjusted253 bars253 conflict close_next close_end".split()
        )
        w.writerows(table)
    print("R102", len(block), sum(r[2] for r in block), sum(r[3] for r in block))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
