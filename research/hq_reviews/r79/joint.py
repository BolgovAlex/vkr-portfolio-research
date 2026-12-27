"""Общие даты и единицы пяти работ R78. Только прежние счета разработки"""
from collections import defaultdict
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / "r78/shared"
ARCHIVE = HERE.parent / "r70/archive"
PAIRS = ("B-M", "B-H", "H-M")
YEARS = ("2019", "2020", "2021")
RIGHTS = "dividend_receivables_usd"
SALES = "unsettled_sales_usd"
NAV = "nav_usd"


def need(condition, *key):
    if not condition:
        raise ValueError(key)


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def decimal(value):
    return D(value.numerator) / D(value.denominator)


def log_bp(ratio, n=1):
    return format(decimal(ratio).ln() * 10000 / n, ".10f")


def qualifies(ratio, n=1):
    return int(ratio ** 12 >= F(201, 200) ** n)


def accounts():
    books = defaultdict(dict)
    for row in read(ARCHIVE / "daily.csv"):
        key, day = (row["year"], row["model"]), row["date"]
        book = books[key]
        need(day not in book, key, day)
        amounts = {k: F(row[k]) for k in (NAV, RIGHTS, SALES, "marked_positions_usd", "settled_cash_usd")}
        need(amounts[NAV] > 0 and sum(amounts.values()) == 2 * amounts[NAV], key, day)
        book[day] = amounts
    need(set(books) == {(year, m) for year in YEARS for m in "HBM"}, "books")
    for year in YEARS:
        calendar = sorted(books[year, "H"])
        for m in "HBM":
            need(list(books[year, m]) == calendar, year, m)
    return books


def relative(books, year, pair, start, end, subtract=()):
    def ratio(day):
        def capital(m):
            row = books[year, m][day]
            v = row[NAV] - sum(row[k] for k in subtract)
            need(v > 0, year, m, day, subtract)
            return v
        return capital(pair[0]) / capital(pair[-1])
    return ratio(end) / ratio(start)


def periods(books):
    detail = []
    summary = []
    grid = read(SHARED / "periods.csv")
    gross = defaultdict(F)
    counts = defaultdict(int)
    for row in read(SHARED / "batches.csv"):
        key = row["year"], row["model"]
        proxy, amount, fee = (F(row[k]) for k in ("pre_proxy_usd", "gross_usd", "fees_usd"))
        need(proxy == books[key][row["execution"]][NAV] + fee > 0, key)
        need(amount * F(3, 10000) == fee, key)
        need(row["strict_status"] == ("OK" if counts[key] == 0 else "UNKNOWN"), key)
        if not counts[key]:
            need(proxy == 100000, key)
        gross[key] += amount / proxy
        counts[key] += 1
    need(set(gross) == set(books) and set(counts.values()) == {12}, "batches")
    for year in YEARS:
        windows = [w for w in grid if w["year"] == year and w["kind"] == "complete"]
        need([int(w["i"]) for w in windows] == list(range(1, 12)), year)
        days = list(books[year, "H"])
        for i, w in enumerate(windows):
            a, b = w["start"], w["end"]
            need(days.index(b) - days.index(a) == int(w["sessions"]) > 0, year, i)
            need(not i or a == windows[i - 1]["end"], year, i)
            ratios = {}
            for pair in PAIRS:
                values = [relative(books, year, pair, a, b, omit)
                          for omit in ((), (RIGHTS,), (SALES,), (RIGHTS, SALES))]
                full = ratios[pair] = values[0]
                detail.append(dict(year=year, i=i+1, start=a, end=b, sessions=w["sessions"], pair=pair,
                                   ratio=full, d_bp=log_bp(full), positive=int(full > 1),
                                   meets=qualifies(full), omit_rights_bp=log_bp(values[1]),
                                   omit_sales_bp=log_bp(values[2]), omit_both_bp=log_bp(values[3])))
            need(ratios["B-M"] == ratios["B-H"] * ratios["H-M"], year, i)
        for pair in PAIRS:
            section = [r for r in detail if r["year"] == year and r["pair"] == pair]
            growth = relative(books, year, pair, windows[0]["start"], windows[-1]["end"])
            linked = F(1)
            for r in section:
                linked *= r["ratio"]
            need(linked == growth, year, pair)
            x, y = pair[0], pair[-1]
            spread = gross[year, x] - gross[year, y]
            gap = books[year, x][days[-1]][NAV] - books[year, y][days[-1]][NAV]
            extreme = lambda fn: fn(section, key=lambda row: row["ratio"])["i"]
            summary.append(dict(year=year, pair=pair, intervals=len(section), mean_bp=log_bp(growth, 11),
                                meets_mean=qualifies(growth, 11), positive=sum(r["positive"] for r in section),
                                meets=sum(r["meets"] for r in section), min_i=extreme(min), max_i=extreme(max),
                                annual_turnover_gap_proxy_pp=format(decimal(spread) * 100, ".10f"),
                                strict_turnover="UNKNOWN", annual_gap_usd=format(decimal(gap), ".6f")))
    return detail, summary


def build(dest):
    with localcontext() as ctx:
        ctx.prec = 64
        detail, summary = periods(accounts())
    need((len(detail), len(summary)) == (99, 9), "shape")
    dest.mkdir()
    for name, rows in (("comparisons", detail), ("annual", summary)):
        with (dest / (name + ".csv")).open("w", encoding="ascii", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        print("MATCH", name, len(rows))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
