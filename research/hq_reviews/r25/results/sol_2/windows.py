"""Проверка ключей готовой сетки, котировок и месячных стыков"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from common import (
    CALENDAR, DAILY_SOURCE, END, INPUTS, JAN, MARKET, SHORT_END, SIGNAL_SOURCE, START,
    amount, decimal_text, issue, positive, require, rows, severity,
)


LINK_COLS = (
    "signal", "end", "next_signal", "security_id", "old_v1_security_id", "new_v1_security_id",
    "old_close_usd", "new_mark_usd", "old_share_factor", "new_provider_scale", "difference_usd",
    "status", "reason",
)
COVERAGE_COLS = (
    "signal", "security_id", "active", "execution", "end", "expected_closes", "usable_closes",
    "unknown_closes", "stopped_closes", "start_mark_status", "end_close_status", "next_signal",
    "link_status", "status",
)
MARK_COLUMNS = (
    "signal_date", "security_id", "v1_security_id", "signal_at_utc", "next_scheduled_session",
    "nominal_mark_admitted", "mark_status", "close_nominal_candidate_usd", "provider_to_nominal_scale",
)
CLOSE_COLUMNS = (
    "signal_date", "date", "security_id", "quote_status", "nominal_close_candidate_usd",
    "share_factor_from_anchor", "cash_failure", "basis_failure",
)


@dataclass(frozen=True)
class Window:
    signal: str
    execution: str
    end: str
    days: tuple[str, ...]
    keys: dict[str, int]


def grouped(items, columns):
    out = defaultdict(list)
    for row in items:
        out[tuple(row[field] for field in columns)].append(row)
    return out


def grid(root, calendar_verified):
    windows = sorted(rows(root / INPUTS / "windows.csv"), key=lambda row: row["signal"])
    sessions = grouped(rows(root / INPUTS / "sessions.csv"), ("signal",))
    universe = grouped(rows(root / INPUTS / "universe.csv"), ("signal",))
    signals = [r["signal"] for r in windows]
    require(len(signals) == len(set(signals)) == 12 and signals[0] == START and signals[-1] == "2020-11-30",
            "window_signals")
    require(set(sessions) == set(universe) == {(s,) for s in signals}, "window_membership")
    result, known = [], set()
    for window, end in zip(windows, [*signals[1:], END]):
        signal = window["signal"]
        days = tuple(r["date"] for r in sessions[signal,])
        items = universe[signal,]
        ids = {r["security_id"]: int(r["active"]) for r in items}
        active = [r for r in items if r["active"] == "1"]
        require(window["end"] == end and days == tuple(sorted(set(days))) and days and
                signal < days[0] == window["execution"] <= days[-1] == end, "window_dates")
        require(len(ids) == len(items) and set(ids.values()) <= {0, 1} and len(active) == 16 and
                sorted(int(r["ordinal"]) for r in active) == list(range(1, 17)), "universe_keys")
        require(set(ids) == known | {r["security_id"] for r in active}, "cumulative_keys")
        require((len(days), len(active), len(ids), len(days) * len(ids)) ==
                tuple(int(window[f]) for f in ("sessions", "active", "known", "daily_keys")), "window_counts")
        result.append(Window(signal, window["execution"], end, days, ids))
        known = set(ids)
    days = [d for w in result for d in w.days]
    require(len(set(days)) == len(days) == 252 and sum(len(w.keys) for w in result) == 490 and
            sum(len(w.keys) * len(w.days) for w in result) == 10319, "full_grid_counts")
    if calendar_verified:
        calendar = [r["date"] for r in rows(root / CALENDAR)
                    if START < r["date"] <= END and r["xnys_trading_session"] == "1"]
        require(days == calendar, "xnys_calendar_mismatch")
    return result


def read_prices(root, windows, path):
    import pyarrow.parquet as pq

    is_daily = path == DAILY_SOURCE
    columns = CLOSE_COLUMNS if is_daily else MARK_COLUMNS
    filters = []
    for w in windows:
        keys = [("signal_date", "=", datetime.fromisoformat(w.signal)),
                ("security_id", "in", list(w.keys))]
        if is_daily:
            keys.append(("date", "in", [datetime.fromisoformat(d) for d in w.days]))
        filters.append(keys)
    result = defaultdict(list)
    for row in pq.read_table(root / path, columns=list(columns), filters=filters).to_pylist():
        start, sid = row["signal_date"].date().isoformat(), row["security_id"]
        key = (start, sid, row["date"].date().isoformat()) if is_daily else (start, sid)
        result[key].append(row)
    return result


@dataclass(frozen=True)
class Quote:
    status: str
    reason: str = ""
    price: Fraction | None = None
    identity: str = ""
    factor: Fraction | None = None


def mark(candidates, window):
    if len(candidates) != 1:
        return Quote("STOP", "duplicate_mark") if candidates else Quote("UNKNOWN", "missing_mark")
    row = candidates[0]
    value = positive(row["close_nominal_candidate_usd"])
    scale = positive(row["provider_to_nominal_scale"])
    identity = row["v1_security_id"] or ""
    if not row["nominal_mark_admitted"] or row["mark_status"] != "conditional_nominal_close":
        return Quote("UNKNOWN", "mark_not_admitted", identity=identity, factor=scale)
    at, next_date = row["signal_at_utc"], row["next_scheduled_session"]
    if at is None or next_date is None:
        return Quote("UNKNOWN", "missing_mark_dates", identity=identity, factor=scale)
    if at.date().isoformat() != window.signal or next_date.date().isoformat() != window.execution:
        return Quote("STOP", "mark_dates_conflict", identity=identity, factor=scale)
    if value is None or scale is None or not identity:
        return Quote("UNKNOWN", "mark_price_basis_or_identity", identity=identity, factor=scale)
    return Quote("PASS", price=value, identity=identity, factor=scale)


def close(candidates):
    if len(candidates) != 1:
        return Quote("STOP", "duplicate_close") if candidates else Quote("UNKNOWN", "missing_close")
    row = candidates[0]
    factor = positive(row["share_factor_from_anchor"])
    price = positive(row["nominal_close_candidate_usd"])
    if row["quote_status"] != "conditional_nominal_vendor_close" or price is None:
        return Quote("UNKNOWN", "close_status_or_price", factor=factor)
    if factor != 1 or row["basis_failure"] is not False or row["cash_failure"] is not False:
        return Quote("UNKNOWN", "close_basis_or_cash", factor=factor)
    return Quote("PASS", price=price, factor=factor)


def link(old_mark, old_close, new_mark):
    state = severity(old_mark.status, old_close.status, new_mark.status)
    if state != "PASS":
        name, quote = next((name, quote) for name, quote in (
            ("old_mark", old_mark), ("old_close", old_close), ("new_mark", new_mark)
        ) if quote.status == state)
        return state, f"{name}:{quote.reason}", None
    if old_mark.identity != new_mark.identity:
        return "UNKNOWN", "different_v1_security_id", None
    difference = new_mark.price - old_close.price
    return ("STOP", "price_mismatch", difference) if difference else ("PASS", "", difference)


def evaluate(windows, marks, closes, log):
    rated_marks, rated_closes = {}, {}
    for w in windows:
        for sid in sorted(w.keys):
            head = rated_marks[w.signal, sid] = mark(marks.get((w.signal, sid), []), w)
            if head.status != "PASS":
                issue(log, head.status, SIGNAL_SOURCE, head.reason, signal=w.signal, security_id=sid)
            for day in w.days:
                quote = rated_closes[w.signal, sid, day] = close(closes.get((w.signal, sid, day), []))
                if quote.status != "PASS":
                    issue(log, quote.status, DAILY_SOURCE, quote.reason, signal=w.signal, date=day, security_id=sid)

    links, coverage = [], []
    for i, w in enumerate(windows):
        following = windows[i + 1].signal if i + 1 < len(windows) else ""
        for sid, active in sorted(w.keys.items()):
            head = rated_marks[w.signal, sid]
            tail = rated_closes[w.signal, sid, w.end]
            counts = Counter(rated_closes[w.signal, sid, d].status for d in w.days)
            link_status = "END_OF_WINDOW"
            if following:
                new = rated_marks[following, sid]
                link_status, reason, diff = link(head, tail, new)
                links.append(dict(zip(LINK_COLS, (
                    w.signal, w.end, following, sid, head.identity, new.identity,
                    decimal_text(tail.price), decimal_text(new.price), decimal_text(tail.factor),
                    decimal_text(new.factor), decimal_text(diff), link_status, reason,
                ))))
                if link_status != "PASS":
                    issue(log, link_status, "links.csv", reason, signal=w.signal, date=w.end, security_id=sid)
            coverage.append(dict(zip(COVERAGE_COLS, (
                w.signal, sid, active, w.execution, w.end, len(w.days), counts["PASS"],
                counts["UNKNOWN"], counts["STOP"], head.status, tail.status, following, link_status,
                severity(head.status, *counts, link_status),
            ))))
    return links, coverage, rated_marks, rated_closes


def check_r21(root, verified, marks, closes, log):
    checked_marks = checked_closes = 0
    for signal in (START, JAN):
        mfile = MARKET / signal / "marks.csv"
        cfile = MARKET / signal / "closes.csv"
        if mfile in verified:
            for row in rows(root / mfile):
                sid = row["security_id"]
                quote = marks.get((signal, sid))
                if quote is None or quote.status != "PASS":
                    issue(log, "UNKNOWN", mfile, "reference_mark_unavailable", signal=signal, security_id=sid)
                elif quote.price == amount(row["mark_usd"]):
                    checked_marks += 1
                else:
                    issue(log, "STOP", mfile, "reference_mark_mismatch", signal=signal, security_id=sid)
        if cfile in verified:
            for row in rows(root / cfile):
                sid, day = row["security_id"], row["date"]
                if not signal < day <= SHORT_END:
                    continue
                quote = closes.get((signal, sid, day))
                if quote is None or quote.status != "PASS":
                    issue(log, "UNKNOWN", cfile, "reference_close_unavailable", signal=signal, date=day, security_id=sid)
                elif quote.price == amount(row["close_usd"]):
                    checked_closes += 1
                else:
                    issue(log, "STOP", cfile, "reference_close_mismatch", signal=signal, date=day, security_id=sid)
    return checked_marks, checked_closes
