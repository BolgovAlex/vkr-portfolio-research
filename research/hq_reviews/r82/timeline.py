"""Пересечение условий учета на трех годовых календарях. Только входы R81"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
PANEL = HQ / "r80" / "panel"


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def read(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write(folder, name, columns, rows):
    with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(columns.split())
        out.writerows(rows)


def span(start, end):
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def at(seq, idx):
    return seq[idx] if idx < len(seq) else "OUTSIDE"


def calendar(folder):
    for line in (HQ / "r81/source.sha256").read_text().splitlines():
        sha, loc = line.split("  ")
        if loc.startswith("research/hq_reviews/r80/panel/"):
            need(sha256((HQ.parents[1] / loc).read_bytes()).hexdigest() == sha, loc)
    days = read(PANEL / "calendar.csv")
    events = read(PANEL / "events.csv")
    book, rights, totals = [], [], []
    for year in ("2019", "2020", "2021"):
        trading, banking = ([r["date"] for r in days if r["year"] == year and r[k] == "1"]
                            for k in ("trading", "settlement"))
        need(trading == sorted(set(trading)) and len(trading) == 253, year)
        need(banking == sorted(set(banking)), year)
        active = defaultdict(dict)
        for r in read(PANEL / f"closes_{year}.csv"):
            if r["ordinal"]:
                d, i = r["date"], r["security_id"]
                need(i not in active[d] and r["year"] == year, d, i)
                active[d][i] = r
        need(set(active) == set(trading[1:]), year)
        stop, acquired, paid = Counter(), Counter(), Counter()
        for e in events:
            if e["year"] != year:
                continue
            d, i = e["date"], e["security_id"]
            if e["status"] != "CONDITIONAL" or e["kind"] != "dividends":
                if i in active[d]:
                    stop[d] += 1
                continue
            need(d in trading and e["scheduled"] and e["scheduled"] >= d, d, i)
            scheduled = e["scheduled"]
            pay = at(trading, bisect_left(trading, scheduled))
            opening = at(trading, bisect_right(trading, pay))
            acquired[d] += 1
            paid[pay] += 1
            days_held = span(d, opening) if opening != "OUTSIDE" else ""
            amount = Decimal(e["cash_usd"])
            product = amount * days_held if days_held != "" else ""
            rights.append((year, d, i, int(i in active[d]), pay, opening, days_held, product))
        stats = Counter()
        for d in trading[1:]:
            quotes = active[d]
            need(len(quotes) == 16, year, d)
            cents = [int(r["cents"]) for r in quotes.values() if r["status"] == "CONDITIONAL"]
            t2 = at(banking, bisect_right(banking, d) + 1)
            opening = at(trading, bisect_right(trading, t2))
            reasons = []
            if len(cents) < 16:
                reasons.append("PRICE")
            if stop[d]:
                reasons.append("EVENT")
            if opening == "OUTSIDE":
                reasons.append("HORIZON")
            status = "+".join(reasons) or "COMPLETE"
            stats[status] += 1
            sessions = days_held = ""
            if opening != "OUTSIDE":
                sessions = trading.index(opening) - trading.index(d)
                days_held = span(d, opening)
            book.append((year, d, len(cents), stop[d], t2, opening, sessions, days_held,
                         acquired[d], paid[d], status))
        totals.extend((year, k, v) for k, v in sorted(stats.items()))
    need(len(book) == 756 and len(rights) == 384, "coverage")
    write(folder, "access", "year date prices active_stops t2 release sessions days all_earned "
          "all_paid conditions", book)
    write(folder, "terms", "year date security_id active payment available calendar_days "
          "usd_days_per_share", rights)
    write(folder, "coverage", "year conditions dates", totals)
    print("MATCH 756 sessions and 384 planned terms")


if __name__ == "__main__":
    calendar(Path(sys.argv[1]))
