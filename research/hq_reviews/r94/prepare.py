"""Входы R94 из сохраненных условных оценок США, без изменения счетов"""

import csv
import sys
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
OLD = HQ / "r91/results"
YEARS = ("2019", "2020", "2021")
WINDOWS = ("YEAR", "CORE", *map(str, range(13)))
KEY = ("year", "window", "start", "end", "model")
METRICS = (
    ("start_usd", "end_usd"),
    ("cash_usd", "sales_usd", "rights_usd", "equity_usd", "nav_usd"),
    ("submitted", "recorded", "missing", "buy_usd", "sell_usd", "fee_usd"),
)


def require(ok, *info):
    if not ok:
        raise ValueError(info)


def read(path):
    with path.open(newline="", encoding="utf-8") as src:
        items = list(csv.DictReader(src))
    require(items and all(None not in row and None not in row.values() for row in items), path)
    return items


def project(row, names):
    return {col: row[col] for col in names}


def write(path, rows):
    with path.open("w", newline="", encoding="utf-8") as dst:
        table = csv.DictWriter(dst, fieldnames=list(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def combine(screens):
    expected = set(product(YEARS, WINDOWS, "HBM"))
    indexed = []
    for screen in screens:
        items = {(r["year"], r["window"], r["model"]): r for r in screen}
        require(len(items) == len(screen) and items.keys() == expected, "keys")
        indexed.append(items)
    rows = []
    dates = {}
    for key in product(YEARS, WINDOWS, "HBM"):
        year, window, model = key
        row = project(indexed[0][key], KEY)
        ab = row["start"], row["end"]
        require(ab[0] < ab[1] and dates.setdefault((year, window), ab) == ab, key, "bounds")
        for group, columns in zip(indexed, METRICS, strict=True):
            require(project(group[key], KEY) == project(row, KEY), key, "dates")
            row.update(project(group[key], columns))
        require(Q(row["start_usd"]) > 0 and Q(row["end_usd"]) == Q(row.pop("nav_usd")) > 0, key, "nav")
        require(sum(Q(row[col]) for col in METRICS[1][:-1]) == Q(row["end_usd"]), key, "balance")
        require(all(Q(row[col]) >= 0 for col in ("rights_usd", "sales_usd", *METRICS[2])), key, "sign")
        require(int(row["submitted"]) == int(row["recorded"]) + int(row["missing"]), key, "submissions")
        if window == "YEAR":
            require(Q(row["start_usd"]) == 100000, key, "start")
        rows.append(row)
    for year in YEARS:
        periods = [dates[year, str(i)] for i in range(13)]
        require(all(p[1] == q[0] for p, q in zip(periods, periods[1:])), year, "chain")
        require(
            dates[year, "YEAR"] == (periods[0][0], periods[-1][1])
            and dates[year, "CORE"] == (periods[1][0], periods[11][1]),
            year,
            "calendar",
        )
    return rows


def validate_days(windows, days):
    grid = {}
    for row in days:
        key = row["year"], row["model"]
        seq = grid.setdefault(key, {})
        require(row["date"] not in seq and Q(row["nav_usd"]) > 0, key, row["date"])
        seq[row["date"]] = row["nav_usd"]
    require(grid.keys() == set(product(YEARS, "HBM")), "accounts")
    for y in YEARS:
        ref = sorted(grid[y, "H"])
        require(all(list(grid[y, m]) == ref for m in "HBM"), y, "dates")
        for r in windows:
            if r["year"] != y:
                continue
            account = grid[y, r["model"]]
            if r["window"] == "YEAR":
                require([r["start"], r["end"]] == [ref[0], ref[-1]], y)
            for k in ("start", "end"):
                require(Q(account[r[k]]) == Q(r[k + "_usd"]), y, k)


def prepare(out):
    rows = combine([read(OLD / f"sol_{i}/output/screen.csv") for i in (2, 3, 4)])
    days = [
        project(row, ("year", "model", "date", "nav_usd")) for row in read(HQ / "r70/archive/daily.csv")
    ]
    validate_days(rows, days)
    out.mkdir()
    write(out / "windows.csv", rows)
    write(out / "days.csv", days)
    print("R94", len(rows), "окон по книгам,", len(days), "дневных состояний")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
