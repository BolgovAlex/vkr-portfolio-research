"""Совместить месяцы двух источников по времени без соединения по инструментам"""

import csv
import hashlib
import itertools
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REF = HERE / "reference"
DEPTH = (1, 12, 61, 62)


def need(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def required(r, k):
    if not r.get(k):
        raise ValueError("UNKNOWN " + k)
    need(r[k].isascii() and r[k].isdecimal(), k)
    return int(r[k])


def descending(v):
    return all(a >= b for a, b in itertools.pairwise(v))


def by_signal(counts, archive):
    answer = []
    for i, (r, a) in enumerate(zip(counts, archive, strict=True)):
        stamp = r["ym"]
        need(
            stamp == a["signal"][:7].replace("-", "")
            and stamp
            == str(
                197112 if i == 0 else (1972 + (i - 1) // 12) * 100 + 1 + (i - 1) % 12
            )
            and a["return_month"] == f"{1972 + i // 12}-{1 + i % 12:02}",
            "alignment",
        )
        n = [required(r, f"n{k}") for k in DEPTH]
        need(
            descending(n)
            and required(r, "new_seen") + required(r, "back") <= n[0] - n[1],
            "counts",
        )
        need(required(a, "members") >= required(a, "x60"), "index")
        answer.append(
            {
                **r,
                **{
                    k: a[k]
                    for k in ("signal", "return_month", "members", "x60", "mask")
                },
            }
        )
    return answer


def check_ex_post(rows, flows, final, windows):
    for r, n, f in zip(rows[:-1], rows[1:], flows, strict=True):
        lost = [required(f, f"lost{k}") for k in DEPTH]
        need(r["ym"] == f["ym"] and descending(lost), "lost")
        retained = required(f, "retained")
        arrivals = required(f, "arrivals")
        need(
            retained + lost[0] == int(r["n1"]) and retained + arrivals == int(n["n1"]),
            "flow",
        )
        need(arrivals == int(n["new_seen"]) + int(n["back"]), "entries")
        for k, v in zip(DEPTH, lost, strict=True):
            need(0 <= int(r[f"n{k}"]) - v <= retained, "retained")
    for r, last in zip(rows, final, strict=True):
        need(r["ym"] == last["ym"], "month")
        kept = [required(last, f"last{k}") for k in DEPTH]
        removed = [int(r[f"n{k}"]) - v for k, v in zip(DEPTH, kept, strict=True)]
        need(
            descending(kept)
            and descending(removed)
            and min(removed) >= 0
            and kept[0] <= int(rows[-1]["n1"]),
            "terminal",
        )
    need(rows and all(rows[-1][f"n{k}"] == final[-1][f"last{k}"] for k in DEPTH), "end")
    for duration, w in zip((25, 35, 40, 50), windows, strict=True):
        n = duration * 12
        need(
            w["years"] == str(duration)
            and rows[-n]["n1"] == w["first"]
            and rows[-1]["n1"] == w["last"]
            and w["both_ends"] == final[-n]["last1"],
            "window",
        )
        size = required(w, "unique_ids")
        need(
            required(w, "always")
            <= required(w, "both_ends")
            <= min(int(w["first"]), int(w["last"])),
            "ends",
        )
        need(
            max(int(r["n1"]) for r in rows[-n:])
            <= size
            <= int(w["first"]) + sum(int(f["arrivals"]) for f in flows[-n + 1 :]),
            "union",
        )


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ")
        need(
            hashlib.sha256((HERE.parents[2] / name).read_bytes()).hexdigest() == sha,
            name,
        )
    table = by_signal(
        read(REF / "current.csv"), read(HERE.parent / "r106/shared/coverage.csv")
    )
    need(len(table) == 600, "length")
    check_ex_post(
        table,
        read(REF / "changes.csv"),
        read(REF / "terminal.csv"),
        read(REF / "windows.csv"),
    )
    dest.mkdir()
    with (dest / "breadth.csv").open("x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=table[0].keys(), lineterminator="\n")
        w.writeheader()
        w.writerows(table)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
