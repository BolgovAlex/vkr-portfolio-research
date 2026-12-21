"""Прием закрепленных таблиц и проверки сохраненного опыта R25"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
from dataclasses import dataclass
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

from month_ledger import (
    DAILY_FIELDS, ENTITLEMENT, HOLDING_FIELDS, STATE_FIELDS, Calendar, Event, Session, Settlement, Trade,
    advance, initial, measure, money, require, signal_rows, snapshot, text, valid_day,
)


BASE = Path("research/hq_reviews/r26")
R25 = BASE.parent / "r25"
PILOT = R25 / "pilot/nominal"
R21 = BASE.parent / "r21/market"
R22_PACKETS = BASE.parent / "r22/packets.py"
SETTLEMENTS = R25 / "results/terra_b/final/settlements.csv"
XNYS = Path("research/s04_next/daily_calendar.csv")
SHORT_CALENDAR = BASE.parent / "r20/prefix/calendar.csv"
ASSIGNMENT = "3d83fad28951a0663bb081c5f4fd672ae82658b3"
START, JAN, PILOT_END, END = "2019-12-31", "2020-01-31", "2020-02-03", "2020-12-30"
BOOKS = ("B", "H", "M")
TRADE_KEY = ("model", "signal", "execution", "security_id")
RIGHT_FIELDS = ("model", "security_id", "origin", "scheduled_date", "amount_usd")
PLANNED_FIELDS = ("model", "signal", *RIGHT_FIELDS[1:])


def table(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, strict=True))


def write(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: text(v) for k, v in row.items()} for row in rows)


def verified(root, records):
    for entry in records:
        name = entry["path"]
        try:
            actual = sha256((root / name).read_bytes()).hexdigest()
        except OSError:
            require(False, "input_gate", "missing_pinned_file", source=name)
        require(actual == entry["sha256"], "input_gate", "source_hash_mismatch", source=name)
    return len(records)


def lock():
    spec = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
    require(spec["assignment_commit"] == ASSIGNMENT and spec["role"] == "sol_2", "input_gate", "assignment_pin")
    return spec["files"]


def indexed(rows, fields):
    out = {}
    for row in rows:
        key = tuple(row[f] for f in fields)
        require(key not in out, "input_gate", "duplicate_key", **dict(zip(fields, key)))
        out[key] = row
    return out


def calendar_from(root):
    dates = tuple(r["date"] for r in table(root / R25 / "inputs/sessions.csv"))
    require(len(dates) == 252 and dates == tuple(sorted(set(dates))) and dates[-1] == END,
            "calendar", "session_keys")
    verified_rules = indexed(table(root / SETTLEMENTS), ("sale_date",))
    require({k[0] for k in verified_rules} == set(dates), "calendar", "settlement_keys")
    rules = {}
    for (day,), row in sorted(verified_rules.items()):
        names = ("settlement_t_plus_2", "first_open_on_or_after", "first_open_strictly_after")
        due, on, after = vals = tuple(row[k] if row[k] not in ("UNKNOWN", "") else None for k in names)
        require(all(v is None or valid_day(v) and day < v <= END for v in vals),
                "calendar", "invalid_settlement_date", date=day)
        if due is None:
            require(on is None and after is None, "calendar", "opening_without_settlement_date", date=day)
        else:
            i, j = bisect_left(dates, due), bisect_right(dates, due)
            require((on, after) == (dates[i] if i < len(dates) else None, dates[j] if j < len(dates) else None),
                    "calendar", "wrong_first_open", date=day)
        rules[day] = Settlement(due, on, after)
    return Calendar(dates, rules)


def packet_gate(root, envelopes, orders, fills):
    spec = importlib.util.spec_from_file_location("r26_r22_packets", root / R22_PACKETS)
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    checker.verify(envelopes, orders, fills=fills)
    return indexed(fills, TRADE_KEY)


def read_terms_and_closes(root, signals, stop):
    closes, terms = defaultdict(dict), {}
    for signal in signals:
        stream = (r for r in table(root / R21 / signal / "closes.csv") if signal < r["date"] <= stop)
        for (day, sid), row in indexed(list(stream), ("date", "security_id")).items():
            require(row["status"] == "conditional_nominal_vendor_close" and money(row["close_usd"]) > 0,
                    "valuation", "pilot_close_status", "UNKNOWN", date=day, security_id=sid)
            require(sid not in closes[day], "valuation", "duplicate_day_price", date=day, security_id=sid)
            closes[day][sid] = money(row["close_usd"])
        stream = (r for r in table(root / R21 / signal / "events.csv") if signal < r["date"] <= stop)
        for key, row in indexed(list(stream), ("security_id", "date")).items():
            require(key not in terms, "dividend", "duplicate_term", security_id=key[0], origin=key[1])
            terms[key] = row["scheduled_date"], money(row["per_share_usd"])
    return closes, terms


@dataclass
class Feed:
    dates: tuple[str, ...]
    sessions: dict[tuple[str, str], Session]
    marks: dict[str, dict]
    active: dict[str, set]
    held_before: dict
    order_count: int
    accrual_count: int
    payment_count: int


def read_feed(root, phase):
    source = root / PILOT / phase
    short = phase == "prefix"
    limit = JAN if short else PILOT_END
    dates = tuple(r["date"] for r in table(root / SHORT_CALENDAR) if START < r["date"] <= limit)
    require(len(dates) == (21 if short else 22) and dates[-1] == limit, "pilot", "short_calendar")
    order_rows, fill_rows = table(source / "orders.csv"), table(source / "fills.csv")
    envelopes = table(source / "packets.csv")
    open_dates = {START: "2020-01-02"} if short else {START: "2020-01-02", JAN: PILOT_END}
    require({(p["model"], p["signal"], p["execution"]) for p in envelopes} ==
            {(m, s, d) for m in BOOKS for s, d in open_dates.items()}, "pilot", "packet_manifest_keys")
    fills = packet_gate(root, envelopes, order_rows, fill_rows)
    require(len(fills) == (30 if short else 64), "pilot", "fill_count")
    closes, terms = read_terms_and_closes(root, open_dates, limit)
    marks, active = {}, {}
    for signal in (START, JAN):
        marks[signal] = {}
        active[signal] = set()
        for (sid,), row in indexed(table(root / R21 / signal / "marks.csv"), ("security_id",)).items():
            require(row["signal"] == signal and money(row["mark_usd"]) > 0,
                    "next_signal", "pilot_mark_invalid", signal=signal, security_id=sid)
            marks[signal][sid] = money(row["mark_usd"])
            if row["active"] == "1":
                active[signal].add(sid)
        require(len(active[signal]) == 16, "next_signal", "active_mark_keys", signal=signal)

    trades, before = defaultdict(list), {}
    for order in order_rows:
        key = tuple(order[f] for f in TRADE_KEY)
        model, signal, day, sid = key
        raw = fills[key]
        q = int(raw["archived_fill"])
        px = money(raw["fill_price_usd"]) if raw["fill_price_usd"] else None
        require(not q or closes.get(day, {}).get(sid) == px, "execution", "saved_fill_close_mismatch",
                model=model, signal=signal, date=day, security_id=sid)
        trades[model, day].append(Trade(model, signal, day, sid, int(order["signed_order"]), q,
                                        px, money(raw["commission_usd"]), money(order["order_limit_usd"])))
        before[key] = int(order["held_at_signal"])

    events, off_day = defaultdict(list), defaultdict(list)
    found, accruals = 0, 0
    event_rows = table(source / "events.csv")
    for row in event_rows:
        m, d, sid, kind, origin = (row[f] for f in ("model", "date", "security_id", "type", "origin"))
        k = dict(model=m, date=d, security_id=sid, origin=origin)
        require(m in BOOKS and START < d <= limit, "dividend", "event_outside_pilot", **k)
        if kind == ENTITLEMENT:
            require((sid, origin) in terms and d in dates, "dividend", "entitlement_without_terms", "UNKNOWN", **k)
            planned, per_share = terms[sid, origin]
            events[m, d].append(Event(m, d, sid, kind, origin, money(row["amount_usd"]), planned, per_share))
            accruals += 1
        else:
            item = Event(m, d, sid, kind, origin, money(row["amount_usd"]))
            if d in dates:
                events[m, d].append(item)
            else:
                off_day[m, dates[bisect_right(dates, d)]].append(item)
            found += 1
    require((accruals, found) == ((15, 6) if short else (15, 9)), "pilot", "event_count")
    for m in BOOKS:
        expected = {(sid, origin) for sid, origin in terms}
        actual = {item.key for d in dates for item in events[m, d] if item.type == ENTITLEMENT}
        require(actual == expected, "dividend", "entitlement_keys", model=m)
    sessions = {(m, d): Session(d, tuple(trades[m, d]), tuple(events[m, d]), closes[d],
                               True, tuple(off_day[m, d])) for m in BOOKS for d in dates}
    return Feed(dates, sessions, marks, active, before, len(fills), accruals, found)


def roll(feed, calendar, mode, book, prior=None):
    state = prior if prior is not None else initial(book, START, mode, "100000", {})
    require(state.model == book and state.mode == mode, "checkpoint", "book_or_mode_change", model=book)
    daily, signal_states, holdings, rights, snapshots, issues = [], [], [], [], {}, []
    if prior is None:
        first = measure(state, feed.marks[START])
        daily.append(first)
        snapshots[START] = snapshot(state)
        info, lots = signal_rows(state, feed.active[START], feed.marks[START], first)
        signal_states.append(info)
        holdings.extend(lots)
    for day in feed.dates:
        if prior is not None and day <= prior.as_of:
            continue
        session = feed.sessions[book, day]
        held = dict(state.positions)
        for fill in session.fills:
            require(held.get(fill.security_id, 0) == feed.held_before[book, fill.signal, day, fill.security_id],
                    "execution", "archived_holdings_differ_from_own_balance", model=book, signal=fill.signal,
                    date=day, security_id=fill.security_id)
        result = advance(state, calendar, session)
        state = result.state
        daily.append(result.valuation)
        issues.extend(result.issues)
        if day == JAN:
            info, lots = signal_rows(state, feed.active[day], feed.marks[day], result.valuation)
            signal_states.append(info)
            holdings.extend(lots)
            rights.extend({**right_row(book, r), "signal": day} for r in state.rights)
        if day in (JAN, PILOT_END):
            snapshots[day] = snapshot(state)
    return daily, signal_states, holdings, rights, snapshots, state, issues


def right_row(book, r):
    return dict(zip(RIGHT_FIELDS, (book, r.security_id, r.origin, r.planned, r.amount)))


def normalized(rows, keys, nums):
    return {key: {k: (money(v) if k in nums else v) for k, v in row.items()}
            for key, row in indexed(rows, keys).items()}


def same(actual, expected, keys, numbers, label):
    left, right = normalized(actual, keys, numbers), normalized(expected, keys, numbers)
    require(left.keys() == right.keys(), "pilot_compare", label + "_keys")
    for key, row in left.items():
        require(row == right[key], "pilot_compare", label + "_values", **dict(zip(keys, key)))


def compare(root, phase, results):
    home = root / PILOT / phase
    fields = (
        ("expected_daily", ("book", "date"), DAILY_FIELDS[2:], [d.row() for r in results for d in r[0]]),
        ("state", ("model", "signal"), STATE_FIELDS[2:], [x for r in results for x in r[1]]),
        ("holdings", ("model", "signal", "security_id"), HOLDING_FIELDS[3:], [x for r in results for x in r[2]]),
        ("planned_open_rights", ("model", "signal", "security_id", "origin"), ("amount_usd",),
         [x for r in results for x in r[3]]),
        ("open_rights", ("model", "security_id", "origin"), ("amount_usd",),
         [right_row(r[5].model, x) for r in results for x in r[5].rights]),
    )
    for name, keys, numeric, actual in fields:
        same(actual, table(home / (name + ".csv")), keys, numeric, phase + "_" + name)
