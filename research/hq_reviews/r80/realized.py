"""Валовые исходы отдельной акции для проверки прогноза по US_TRANSFER_36"""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction as F
import csv
import hashlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PANEL = HERE / "panel"
ACTIVE = HERE.parent / "r79/shared/active.csv"
ENDS = {"2019": "2019-12-31", "2020": "2020-12-30", "2021": "2021-12-31"}
FIELDS = ("year signal ordinal security_id entry exit sessions entry_cents exit_cents "
          "missing_interior bad_events rights_usd outcome status first_problem").split()


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def read(path, *key):
    result = {}
    with path.open(newline="") as src:
        for r in csv.DictReader(src):
            k = tuple(r[name] for name in key)
            need(k not in result and None not in r and None not in r.values(), path.name, k)
            result[k] = r
    return result


def checked():
    products = {p + ".csv" for p in ["marks", "events", "calendar", *("closes_" + y for y in ENDS)]}
    for line in (PANEL / "files.sha256").read_text().splitlines():
        sha, name = line.split("  ")
        path = HERE.parents[2] / name
        need(path.parent == PANEL and hashlib.sha256(path.read_bytes()).hexdigest() == sha, name)
        products.remove(path.name)
    need(not products and hashlib.sha256(ACTIVE.read_bytes()).hexdigest() ==
         "c40d74d57a15ada9e8b649a84a8f34c4451598649e73fac4f016901004205aa6", "active")
    names = read(ACTIVE, "year", "signal", "security_id")
    marks = read(PANEL / "marks.csv", "year", "signal", "security_id")
    need({k: r["ordinal"] for k, r in names.items()} ==
         {k: r["ordinal"] for k, r in marks.items() if r["ordinal"]}, "order")
    calendar = read(PANEL / "calendar.csv", "year", "date")
    events = read(PANEL / "events.csv", "year", "date", "security_id", "kind")
    registered = defaultdict(list)
    for (y, d, i, kind), r in events.items():
        need(calendar[y, d]["trading"] == r["trading"] and r["rows"] == "1", y, d, i)
        registered[y, i].append(r)
    return names, calendar, registered


def quotes(y, names, trading, signals, events):
    rows = read(PANEL / f"closes_{y}.csv", "date", "security_id")
    counts = Counter((r["date"], i) for (a, i), group in events.items() if y == a for r in group)
    checked_rows, seen = {}, set()
    for s, end in zip(signals, signals[1:] + [ENDS[y]]):
        current = {i: r["ordinal"] for (a, sig, i), r in names.items() if (a, sig) == (y, s)}
        need(sorted(int(v) for v in current.values()) == list(range(1, 17)), s)
        seen.update(current)
        for d in trading:
            if not s < d <= end:
                continue
            for i in seen:
                r = rows.pop((d, i))
                need(r["year"] == y and r["signal"] == s and r["ordinal"] == current.get(i, ""), y, d, i)
                need(int(r["event_rows"]) == counts.pop((d, i), 0), y, d, i)
                ok = r["status"] == "CONDITIONAL"
                need(ok == bool(r["cents"]) and (not ok or (r["rows"] == "1" and int(r["cents"]) > 0)), y, d, i)
                checked_rows[d, i] = r["cents"]
    need(not rows and not any(d in trading for d, i in counts), y)
    return checked_rows


def outcome(i, interval, prices, events):
    e, u = interval[0], interval[-1]
    first, last = prices[e, i], prices[u, i]
    missing = [d for d in interval if not prices[d, i]]
    bad, rights = [], Decimal(0)
    for event in events:
        if e < event["date"] <= u:
            if (event["kind"] != "dividends" or event["status"] != "CONDITIONAL"
                    or event["trading"] != "1" or not event["cash_usd"]):
                bad.append(event["date"])
            else:
                rate = Decimal(event["cash_usd"])
                need(rate.is_finite() and rate >= 0, e, i)
                rights += rate
    interior = sum(e < d < u for d in missing)
    if missing or bad:
        return (e, u, len(interval), first, last, interior, len(bad),
                "" if bad else str(rights), "", "UNKNOWN", min(bad + missing))
    result = (F(last) - F(first) + 100 * F(rights)) / F(first)
    return e, u, len(interval), first, last, 0, 0, str(rights), str(result), "CONDITIONAL", ""


def build(dest):
    names, calendar, events = checked()
    rows = []
    for y, end in ENDS.items():
        first = date(int(y)-1, 12, 31)
        days = [(first + timedelta(days=n)).isoformat() for n in range((date.fromisoformat(end) - first).days + 1)]
        need(days == sorted(d for a, d in calendar if a == y), y)
        trading = [d for d in days if calendar[y, d]["trading"] == "1"]
        signals = [d for d in trading if calendar[y, d]["signal"] == "1"]
        need(len(signals) == 12 and len(trading) == 253 and trading[0] == signals[0], y)
        prices = quotes(y, names, trading, signals, events)
        for j, s in enumerate(signals):
            current = sorted((int(r["ordinal"]), i) for (a, sig, i), r in names.items() if (a, sig) == (y, s))
            for n, i in current:
                if j == 11:
                    result = ("",) * 9 + ("NO_HORIZON", "")
                else:
                    interval = trading[trading.index(s)+1:trading.index(signals[j+1])+2]
                    result = outcome(i, interval, prices, events[y, i])
                rows.append([y, s, n, i, *result])
    need(len(rows) == 576 and all(len(r) == len(FIELDS) for r in rows), "size")
    with dest.open("x", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(FIELDS)
        writer.writerows(rows)
    print("MATCH 36 signals", dict(Counter(r[-2] for r in rows)))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
