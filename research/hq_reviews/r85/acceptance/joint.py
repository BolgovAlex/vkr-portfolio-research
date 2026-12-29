"""Пересечение известных на дату условий R85. Никаких состояний торгового счета"""

import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
HQ = ROUND.parent
sys.path.insert(0, str(HERE))
from forecast import audit, need


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def result(role, name):
    return read(ROUND / "results" / role / "output" / (name + ".csv"))


def write(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        out = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def keyed(rows, keys):
    idx = {tuple(r[k] for k in keys.split()): r for r in rows}
    need(len(idx) == len(rows), "повтор ключа", keys)
    return idx


def run(folder):
    folder.mkdir()
    raw = HQ / "r82/shared"
    windows = keyed(read(raw / "schedule.csv"), "year signal")
    marks = read(raw / "marks.csv")
    active = defaultdict(dict)
    for r in marks:
        if r["ordinal"]:
            active[r["year"], r["signal"]][int(r["ordinal"])] = r["security_id"]
    rosters = {key: [codes[j] for j in range(1, 17)] for key, codes in active.items()}
    need(len(windows) == 24 and windows.keys() == rosters.keys(), "dates")
    previous, seen = {}, {}
    for year in ("2019", "2021"):
        last = set()
        cumulative = set()
        for key in sorted(windows):
            if key[0] != year:
                continue
            current = set(rosters[key])
            need(len(current) == 16, key)
            previous[key] = last
            cumulative.update(current)
            seen[key] = cumulative.copy()
            last = current
    forecast, strict = audit(result("astra", "bounds") + result("sol_1", "bounds"), rosters)
    write(folder, "forecast", forecast)
    signature = "year signal date phase security_id"
    cash = keyed(result("sol_2", "coverage"), signature)
    prices = keyed(result("sol_4", "coverage"), signature)
    need(len(cash) == 18941 and cash.keys() == prices.keys(), "phase keys")
    tape = {}
    by_day = defaultdict(set)
    days = defaultdict(list)
    for row in read(raw / "calendar.csv"):
        if row["trading"] == "1":
            days[row["year"]].append(row["date"])
    expected = {}
    for (year, s), w in windows.items():
        expected[year, s, s, "MARK"] = seen[year, s]
        for date in days[year]:
            if s < date <= w["end"]:
                expected[year, s, date, "CLOSE"] = seen[year, s]
    closes = [r for y in ("2019", "2021") for r in read(HQ / f"r80/panel/closes_{y}.csv")]
    for phase, rows in [("MARK", marks), ("CLOSE", closes)]:
        for row in rows:
            year, s, code = row["year"], row["signal"], row["security_id"]
            d = row.get("date", s)
            key = year, s, d, phase, code
            need(key not in tape, key)
            tape[key] = row
            by_day[key[:-1]].add(code)
    need(len(expected) == 528 and by_day == expected and tape.keys() == prices.keys(), "panel")
    gaps = {}
    for key, source in tape.items():
        y, s, d, phase, code = key
        first = phase == "CLOSE" and d == windows[y, s]["next_session"]
        is_active = code in rosters[y, s]
        old = code in previous[y, s]
        group = ("KEEP" if old else "NEW") if is_active else ("EXIT" if old else "OLD")
        incoming = old if phase == "MARK" or first else old or is_active
        order = (phase == "MARK" or first) and (old or is_active)
        missing = source["status"] == "UNKNOWN"
        need(missing == (not source["cents"]), key, "quote")
        attrs = {
            "group": group,
            "first": str(int(first)),
            "incoming_possible": str(int(incoming)),
            "order_possible": str(int(order)),
            "price_possible": str(int(incoming or order)),
        }
        for module in (prices, cash):
            need(all(module[key][k] == v for k, v in attrs.items()), key, "coverage")
        need(
            prices[key]["reason"] == source["reason"] and int(prices[key]["missing"]) == missing,
            key,
            "reason",
        )
        if missing:
            gaps[key] = prices[key]
    events = keyed(result("sol_3", "events"), "year signal date security_id kind")
    source_events = keyed(read(raw / "events.csv"), "year signal date security_id kind")
    need(events.keys() == source_events.keys() and len(events) == 286, "events")
    count = Counter(k[:4] for k in events)
    for row in closes:
        need(
            count[tuple(row[k] for k in ("year", "signal", "date", "security_id"))]
            == int(row["event_rows"]),
            "event rows",
        )
    stops = {}
    for (y, s, d, code, kind), r in events.items():
        key = y, s, d, "CLOSE", code
        base = source_events[y, s, d, code, kind]
        need(all(cash[key][v] == r[v] for v in ("group", "first", "incoming_possible")), key, "pre-trade")
        unsupported = kind != "dividends" or base["status"] != "CONDITIONAL"
        need(
            int(r["unsupported"]) == unsupported
            and r["status"] == base["status"]
            and r["scheduled"] == (base["scheduled"] or "UNKNOWN"),
            key,
            "event terms",
        )
        if unsupported:
            need(key not in stops, key, "multiple events")
            stops[key] = r
    exits = keyed(result("sol_4", "exits"), "year signal security_id")
    exit_set = {(y, s, k) for (y, s), codes in previous.items() for k in codes - set(rosters[y, s])}
    need(len(exits) == 115 and exits.keys() == exit_set, "exits")
    for (y, s, code), r in exits.items():
        d = windows[y, s]["next_session"]
        mark = int(tape[y, s, s, "MARK", code]["cents"])
        close = int(tape[y, s, d, "CLOSE", code]["cents"])
        limit = (mark * 95 + 99) // 100
        need(
            d == r["date"]
            and close >= limit
            and r["price_test"] == "INSIDE"
            and (mark, close, limit)
            == tuple(int(r[k]) for k in ["mark_cents", "close_cents", "limit_cents"])
            and F(r["gap_bp"]) == F(10000 * (close - limit), close),
            code,
            s,
            "limit",
        )
    dependent = {k for k in gaps if gaps[k]["price_possible"] == "1"}
    need(dependent == {k for k in stops if stops[k]["incoming_possible"] == "1"}, "overlap")
    rows = []
    for key in sorted(dependent):
        y, s, d, phase, code = key
        r = gaps[key]
        first = windows[y, s]["next_session"]
        need(
            phase == "CLOSE" and d > first and r["reason"] == "BASIS" and stops[key]["kind"] == "dividends",
            key,
        )
        exit_row = exits.get((y, s, code))
        # Пересечение публикуется без превращения условного вывода в факт продажи
        rows.append(
            {
                "year": y,
                "signal": s,
                "first_close": first,
                "date": d,
                "security_id": code,
                "group": r["group"],
                "reason": r["reason"],
                "event": stops[key]["kind"],
                "H": "STRICT" if (y, s, "H", code) in strict else "UNKNOWN",
                "B": "STRICT" if (y, s, "B", code) in strict else "UNKNOWN",
                "M": "STRICT" if (y, s, "M", code) in strict else "UNKNOWN",
                "exit_price_test": exit_row["price_test"] if exit_row else "NA",
                "actual_position": "UNKNOWN",
            }
        )
    write(folder, "overlap", rows)
    summary = []
    for y in ("2019", "2021"):
        left = [r for r in rows if r["year"] == y]
        gap = [k for k in gaps if k[0] == y]
        events_unknown = [k for k in stops if k[0] == y]
        summary.append(
            {
                "year": y,
                "full_keys": sum(k[0] == y for k in cash),
                "mark_gaps": sum(k[3] == "MARK" for k in gap),
                "close_gaps": sum(k[3] == "CLOSE" for k in gap),
                "gaps_excluded": len(gap) - len(left),
                "unsupported": len(events_unknown),
                "events_excluded": len(events_unknown) - len(left),
                "remaining_keys": len(left),
                "dates": len({r["date"] for r in left}),
                "issues": len({r["security_id"] for r in left}),
                "first_possible": min(r["date"] for r in left),
                "exit_only": sum(r["group"] == "EXIT" for r in left),
                "strict_B": sum(r["B"] == "STRICT" for r in left),
            }
        )
    write(folder, "summary", summary)
    print("R85", len(cash), len(events), len(exits), len(gaps), len(stops), len(rows), len(strict))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
