"""Пересечения дат, денежных событий и цен R80 без торговых решений"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from fractions import Fraction as F
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
PANEL = HQ / "r80" / "panel"
YEARS = ("2019", "2020", "2021")
SIGNAL = ("year", "signal", "security_id")
SESSION = ("year", "date", "security_id")


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def read(path, *key):
    result = {}
    with path.open(newline="", encoding="utf-8") as file:
        for r in csv.DictReader(file):
            k = tuple(r[name] for name in key)
            need(None not in r and None not in r.values() and k not in result, path.name, k)
            result[k] = r
    return result


def write(folder, name, fields, rows):
    with (folder / name).open("x", encoding="utf-8", newline="") as file:
        out = csv.writer(file, lineterminator="\n")
        out.writerow(fields.split())
        for row in rows:
            need(len(row) == len(fields.split()), name)
            out.writerow(row)


def date_at(days, i):
    return days[i] if i < len(days) else "OUTSIDE"


def calendar(folder):
    table = read(PANEL / "calendar.csv", "year", "date")
    gates, trades, rows = {}, {}, []
    for y in YEARS:
        days = sorted(d for a, d in table if y == a)
        sessions = [d for d in days if table[y, d]["trading"] == "1"]
        cash = [d for d in days if table[y, d]["settlement"] == "1"]
        signals = [d for d in sessions if table[y, d]["signal"] == "1"]
        need(len(signals) == 12 and len(sessions) == 253 and sessions[0] == signals[0], y)
        trades[y] = sessions
        for s, end in zip(signals, signals[1:] + sessions[-1:]):
            window = [d for d in sessions if s < d <= end]
            gates[y, s] = window
            for j, d in enumerate(window, 1):
                t2 = date_at(cash, bisect_right(cash, d) + 1)
                release = date_at(sessions, bisect_right(sessions, t2))
                rows.append((y, s, d, j, t2, release))
    need(len(rows) == 756 and len(gates) == 36, "calendar")
    write(folder, "clock.csv", "year signal date step settlement release", rows)
    return gates, trades


def prices(folder, gates):
    marks = read(PANEL / "marks.csv", *SIGNAL)
    closes = {}
    for y in YEARS:
        closes.update(read(PANEL / f"closes_{y}.csv", *SESSION))
    need(len(marks) == 1346 and len(closes) == 28404, "panel")
    rows = []
    for (y, s, i), mark in sorted(marks.items()):
        d = gates[y, s][0]
        c = closes[y, d, i]
        need(c["ordinal"] == mark["ordinal"] and c["signal"] == s, y, d, i)
        p, q = mark["cents"], c["cents"]
        limits = (105 * int(p) // 100, (95 * int(p) + 99) // 100) if p else ("", "")
        if p and q:
            buy, sell = limits
            result = (int(int(q) <= buy), int(int(q) >= sell))
        else:
            result = ("UNKNOWN", "UNKNOWN")
        rows.append((y, s, i, mark["ordinal"], d, p, q, *limits, *result))
    columns = "year signal security_id ordinal date mark_cents close_cents buy_limit sell_limit buy_ok sell_ok"
    write(folder, "orders_grid.csv", columns, rows)
    return closes


def claims(folder, sessions, closes):
    actions = read(PANEL / "events.csv", *SESSION, "kind")
    obs = read(HQ / "r80/outcomes.csv", *SIGNAL)
    active = read(HQ / "r79/shared/active.csv", *SIGNAL)
    need(obs.keys() == active.keys() and len(obs) == 576, "universe")
    coverage = Counter()
    events = defaultdict(list)
    for (y, d, i, kind), item in actions.items():
        coverage[y, d, i] += int(item["rows"])
        need(item["trading"] == "1" and closes[y, d, i]["signal"] == item["signal"], y, d, i)
        events[y, i].append((d, item))
    for k, c in closes.items():
        need(int(c["event_rows"]) == coverage[k], k)
    grid = []
    for (y, s, i), r in sorted(obs.items()):
        need(int(r["ordinal"]) == int(active[y, s, i]["ordinal"]), y, s, i)
        if r["status"] == "NO_HORIZON":
            need(not r["outcome"], y, s, i)
            continue
        e, u, days = r["entry"], r["exit"], sessions[y]
        rights = paid = spendable = F(0)
        reasons = []
        for d, v in events[y, i]:
            if not e < d <= u:
                continue
            if v["status"] != "CONDITIONAL" or v["kind"] != "dividends":
                reasons.append(d)
                continue
            value = F(v["cash_usd"])
            due = date_at(days, bisect_left(days, v["scheduled"]))
            rights += value
            if due <= u:
                paid += value
            if due < u:
                spendable += value
        need(len(reasons) == int(r["bad_events"]), y, s, i)
        if reasons:
            need(not r["rights_usd"] and not r["outcome"], y, s, i)
            sums = ("", "", "")
        else:
            need(F(r["rights_usd"]) == rights and rights >= paid >= spendable >= 0, y, s, i)
            sums = (rights, paid, spendable)
        if r["status"] == "CONDITIONAL":
            start, end = [F(closes[y, d, i]["cents"]) / 100
                          for d in (e, u)]
            need(F(r["outcome"]) == (end - start + rights) / start and not reasons, y, s, i)
        grid.append((y, s, i, e, u, r["status"], *sums))
    need(len(grid) == 528, len(grid))
    write(folder, "rights.csv", "year signal security_id entry exit status accrued paid available", grid)
    print("MATCH 756 sessions, 1346 signal marks, 528 intervals", dict(Counter(x[5] for x in grid)))


def build(folder):
    folder.mkdir()
    windows, days = calendar(folder)
    closes = prices(folder, windows)
    claims(folder, days, closes)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
