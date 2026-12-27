"""Совместные статические проверки R82. Счета или заявки здесь не строятся"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
from decimal import Decimal
from itertools import permutations
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
DATA = HQ / "r82/shared"
RESULTS = HQ / "r82/results"
YEARS = ("2019", "2021")
DAY = "year signal date"
ISSUE = DAY + " security_id"


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def index(rows, columns):
    keys = columns.split()
    out = {tuple(r[k] for k in keys): r for r in rows}
    need(len(out) == len(rows), columns, "duplicate")
    return out


def role(name, file, keys):
    return index(read(RESULTS / name / "output" / file), keys)


def save(path, columns, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        out = csv.writer(stream, lineterminator="\n")
        out.writerow(columns.split())
        out.writerows(rows)


def sensitivity(universe, dest):
    key = "year signal method mode source destination"
    kelly = role("astra", "pairs.csv", key)
    cov = role("sol_1", "pairs.csv", key)
    need((len(kelly), len(cov)) == (23040, 11520), "pair counts")
    result = []
    for (year, signal), members in sorted(universe.items()):
        ids = [members[i] for i in range(1, 17)]
        for mode in ("separate", "once"):
            peaks = {"history": [], "boosted_market": []}
            risk = []
            for src, dst in permutations(ids, 2):
                for method, points in peaks.items():
                    prefix = (year, signal, method, mode)
                    a, b = prefix + (src, dst), prefix + (dst, src)
                    peak = Decimal(kelly[a]["peak_bp"])
                    row = int(kelly[a]["row"])
                    need(peak >= 0 and peak == Decimal(kelly[b]["peak_bp"]) and
                         1 <= row <= 60 and row == int(kelly[b]["row"]), "peak", a)
                    points.append((peak, src, dst, row))
                    if method == "history":
                        sd = Decimal(cov[a]["sd_bp"])
                        need(0 <= sd <= peak and sd == Decimal(cov[b]["sd_bp"]), "sd", a)
                        risk.append((sd, src, dst))
            h, b = [max(p, key=lambda x: x[0]) for p in peaks.values()]
            m = max(risk, key=lambda x: x[0])
            result.append((year, signal, mode, *h, *b, *m, b[0] - h[0], int(h[1:3] == b[1:3])))
    need(len(result) == 48, "scope")
    save(dest / "sensitivity.csv", "year signal mode h_peak_bp h_from h_to h_row "
         "b_peak_bp b_from b_to b_row m_sd_bp m_from m_to b_minus_h_peak_bp same_pair", result)


def first(days, d, shift=0):
    if d in ("UNKNOWN", "OUTSIDE"):
        return d
    pos = bisect_left(days, d) if not shift else bisect_right(days, d) + shift - 1
    return days[pos] if pos < len(days) else "OUTSIDE"


def access(next_signal, available):
    if next_signal == "NO_DECISION":
        return next_signal
    if available in ("UNKNOWN", "OUTSIDE"):
        return available
    return "YES" if available <= next_signal else "NO"


def match(entry, **expected):
    for k, v in expected.items():
        need(entry[k] == str(v), entry.get("date"), entry.get("security_id"), k, entry[k], v)


def dates(universe, dest):
    calendar = read(DATA / "calendar.csv")
    events = index(read(DATA / "events.csv"), ISSUE + " kind")
    stopped = {k[:4] for k, e in events.items() if e["status"] == "STOP"}
    sessions = role("sol_2", "sessions.csv", DAY)
    divs = role("sol_3", "access.csv", ISSUE)
    sales = role("sol_4", "access.csv", ISSUE)
    timeline, pairs = [], []
    for year in YEARS:
        grid = [r for r in calendar if r["year"] == year]
        dates = [r["date"] for r in grid if r["trading"] == "1"]
        settle = [r["date"] for r in grid if r["settlement"] == "1"]
        signals = [r["date"] for r in grid if r["signal"] == "1"]
        need(len(signals) == 12 and len(dates) == 253 and dates[0] == signals[0], year)
        by_date = defaultdict(dict)
        closes = index(read(HQ / f"r80/panel/closes_{year}.csv"), ISSUE)
        for key, record in closes.items():
            by_date[key[:3]][key] = record
        need(len(by_date) == 252, "sessions", year)
        cumulative = set()
        for d in dates[1:]:
            s = signals[bisect_left(signals, d) - 1]
            due = first(signals, d)
            due = "NO_DECISION" if due == "OUTSIDE" else due
            day = year, s, d
            rows = by_date[day]
            active = {day + (i,) for i in universe[year, s].values()}
            cumulative.update(k[3] for k in active)
            need(set(k[3] for k in rows) == cumulative and len(active) == 16 and
                 {k for k, r in rows.items() if r["ordinal"]} == active, day, "members")
            missing = {k for k, r in rows.items() if r["status"] != "CONDITIONAL"}
            gaps = missing | stopped
            match(sessions[day], next_signal=due, active=16, cumulative=len(rows),
                  missing_active=len(active & missing), missing_all=len(missing),
                  stops_active=len(active & stopped), stops_all=len(rows.keys() & stopped))
            t2 = first(settle, d, 2)
            free = first(dates, t2, 1)
            sale = access(due, free)
            for k in sorted(active):
                net = "" if k in missing else int(rows[k]["cents"]) * 9997
                match(sales[k], next_signal=due, settlement=t2, available=free, access=sale,
                      net_micro=net)
                e = events.get(k + ("dividends",))
                if e is None:
                    continue
                pay = first(dates, e["scheduled"]) if e["status"] == "CONDITIONAL" else "UNKNOWN"
                ready = first(dates, pay, 1)
                div = access(due, ready)
                match(divs[k], next_signal=due, payment=pay, available=ready, access=div)
                known = {"YES", "NO"}
                comparison = sale + "_" + div if net != "" and sale in known and div in known else ""
                pairs.append((*k, due, int(net != ""), t2, free, sale, pay, ready, div,
                              access(due, pay), comparison))
            timeline.append((*day, due, t2, free, access(due, t2), sale, 16-len(active & missing),
                             len(active & gaps), len(rows.keys() & gaps), len(rows)))
    need(len(timeline) == len(sessions) == 504 and len(sales) == 8064 and
         len(pairs) == len(divs), "totals")
    save(dest / "dates.csv", DAY + " next_signal settlement available at_settlement sale "
         "known_prices incomplete_active incomplete_all cumulative", timeline)
    save(dest / "events.csv", ISSUE + " next_signal price_known settlement sale_available sale "
         "payment dividend_available dividend at_payment sale_dividend", pairs)


def main(dest):
    universe = defaultdict(dict)
    for r in read(DATA / "marks.csv"):
        if r["ordinal"]:
            universe[r["year"], r["signal"]][int(r["ordinal"])] = r["security_id"]
    sensitivity(universe, dest)
    dates(universe, dest)
    print("MATCH 23040 peaks, 11520 deviations, 504 sessions and 8064 sale conditions")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
