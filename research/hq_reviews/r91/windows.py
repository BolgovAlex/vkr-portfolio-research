"""Сетка календарного года и связь с внутренними периодами трех счетов"""

import csv
import hashlib
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent


def load(file):
    with (HQ / file).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def unique(rows, key):
    by_key = {tuple(r[s] for s in key.split()): r for r in rows}
    assert len(by_key) == len(rows)
    return by_key


def chain(periods, dates):
    assert [int(r["i"]) for r in periods] == list(range(13))
    assert [r["kind"] for r in periods] == ["opening"] + ["complete"] * 11 + ["closing"]
    assert len(set(dates)) == len(dates) and sorted(dates) == dates
    i = 0
    for p in periods:
        n = int(p["sessions"])
        assert n > 0 and dates[i] == p["start"] and dates[i + n] == p["end"]
        i += n
    assert i == len(dates) - 1


def make():
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        assert hashlib.sha256((HERE.parents[2] / name).read_bytes()).hexdigest() == digest, name
    daily = unique(load("r70/archive/daily.csv"), "year model date")
    cal = unique(load("r78/shared/periods.csv"), "year i")
    batches = unique(load("r78/shared/batches.csv"), "year model execution")
    core = unique(load("r90/shared/accounts.csv"), "year period model")
    assert [len(obj) for obj in [daily, cal, batches, core]] == [2280, 39, 108, 99]
    for year in ("2019", "2020", "2021"):
        periods = [cal[year, str(i)] for i in range(13)]
        dates = sorted(d for y, m, d in daily if (y, m) == (year, "H"))
        chain(periods, dates)
        for book in "HBM":
            assert sorted(d for y, m, d in daily if (y, m) == (year, book)) == dates
            assert Fraction(daily[year, book, dates[0]]["nav_usd"]) == 100000
            keys = sorted(d for y, m, d in batches if (y, m) == (year, book))
            assert keys == [r["end"] for r in periods[:12]]
        for r in periods:
            i, s, t = r["i"], r["start"], r["end"]
            for book in "HBM":
                left, right = [daily[year, book, d]["nav_usd"] for d in (s, t)]
                batch = batches.get((year, book, t))
                if batch is not None:
                    assert Fraction(batch["nav_after_usd"]) == Fraction(right)
                if r["kind"] == "complete":
                    a = core[year, i, book]
                    assert [s, t, left, right] == [
                        a[k] for k in ("start", "end", "nav_start_usd", "nav_end_usd")
                    ]
                    assert Fraction(a["exit_fee_usd"]) == Fraction(batch["fees_usd"])
                yield (
                    year,
                    i,
                    r["kind"],
                    s,
                    t,
                    r["sessions"],
                    book,
                    left,
                    right,
                    batch["fees_usd"] if batch else "0",
                )


def main(file):
    rows = list(make())
    assert len(rows) == 117
    with file.open("x", encoding="utf-8", newline="") as stream:
        w = csv.writer(stream, lineterminator="\n")
        w.writerow("year period kind start end transitions model start_usd end_usd fee_usd".split())
        w.writerows(rows)
    print("R91 3 starts, 39 periods, 117 observations")


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Нужны включенные проверки")
    main(Path(sys.argv[1]))
