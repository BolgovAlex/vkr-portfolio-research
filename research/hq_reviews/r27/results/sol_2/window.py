"""Один шаг от сигнала до границы окна на уже данных исполнениях"""

import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import io
import re

from research.hq_reviews.r22 import packets
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger


START, END = "2019-12-31", "2020-12-30"
PACKET_FIELDS = (*packets.PACKAGE, "order_count", "orders_sha256")
FILL_FIELDS = (*packets.TRADE, "archived_fill", "fill_price_usd", "commission_usd")


@dataclass(frozen=True)
class Window:
    model: str
    signal: str
    execution: str
    boundary: str
    boundary_type: str
    mode: str

    @property
    def key(self):
        return dict(model=self.model, signal=self.signal, execution=self.execution)


@dataclass(frozen=True)
class TrustedHashes:
    snapshot: str
    packets: str
    orders: str


@dataclass(frozen=True)
class PacketFiles:
    packets: bytes
    orders: bytes
    fills: bytes


@dataclass(frozen=True)
class Close:
    signal: str
    date: str
    security_id: str
    usd: str | Fraction | None
    status: str
    reason: str = ""


@dataclass(frozen=True)
class DatedSession:
    date: str
    closes: tuple[Close, ...]
    events: tuple[ledger.Event, ...]
    certified: bool
    off_session_payments: tuple[ledger.Event, ...] = ()


@dataclass(frozen=True)
class SignalData:
    window: dict
    universe: tuple[dict, ...]
    marks: tuple[dict, ...]


@dataclass(frozen=True)
class WindowResult:
    daily: tuple[ledger.Daily, ...]
    checkpoint: dict
    checkpoint_sha256: str
    next_decision: decision.DecisionInput | None
    issues: tuple[dict, ...]
    sessions_processed: int


def require(ok, window, action, reason, status="STOP", **where):
    ledger.require(ok, action, reason, status, **(window.key | where))


def check_digest(expected, window, field, raw=None):
    require(isinstance(expected, str) and re.fullmatch(r"[a-f0-9]{64}", expected), window, "input_gate",
            f"unproved_{field}_sha256", "UNKNOWN")
    if raw is not None:
        require(isinstance(raw, bytes) and sha256(raw).hexdigest() == expected, window, "input_gate",
                f"{field}_sha256_mismatch")


def csv_rows(data, columns):
    src = csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
    if tuple(src.fieldnames or ()) != tuple(columns):
        raise ValueError("csv_header")
    rows = list(src)
    if any(None in row or None in row.values() for row in rows):
        raise ValueError("csv_row_width")
    return rows


def encode_csv(fields, rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def bind_trades(window, files, trust, held):
    """Проверить два закрепления до разбора таблиц и затем проверить опись R22"""
    check_digest(trust.packets, window, "packets", files.packets)
    check_digest(trust.orders, window, "orders", files.orders)
    try:
        manifest = csv_rows(files.packets, PACKET_FIELDS)
        orders = csv_rows(files.orders, packets.FIELDS)
        fills = csv_rows(files.fills, FILL_FIELDS)
    except (ValueError, TypeError, csv.Error, AttributeError) as exc:
        raise ledger.LedgerError("STOP", "packet", "invalid_packet_csv", **window.key) from exc
    package = tuple(window.key.values())
    require(len(manifest) == 1, window, "packet", "one_declared_package_required",
            "UNKNOWN" if not manifest else "STOP")
    require(tuple(manifest[0][f] for f in packets.PACKAGE) == package, window, "packet", "other_declared_package")
    try:
        packets.verify(manifest, orders, fills=fills)
    except (ValueError, KeyError) as exc:
        detail = exc.args[0] if exc.args else ()
        if isinstance(detail, tuple) and len(detail) == 3 and detail[:2] == ("fills", "missing or extra"):
            expected = packets.unique(orders).keys()
            actual = packets.unique(fills).keys()
            unexpected = actual - expected
            bad_key = min(unexpected or (expected - actual))
            reason = "unexpected_fill_key" if unexpected else "missing_fill"
            raise ledger.LedgerError("STOP" if unexpected else "UNKNOWN", "packet", reason,
                                     **dict(zip(packets.TRADE, bad_key))) from exc
        if isinstance(detail, tuple) and len(detail) == 2 and detail[0] == "duplicate":
            raise ledger.LedgerError("STOP", "packet", "duplicate_packet_or_trade_key",
                                     **(window.key | dict(zip(packets.TRADE, detail[1])))) from exc
        raise ledger.LedgerError("STOP", "packet", "r22_manifest_or_keys", **window.key) from exc

    by_order = packets.unique(orders)
    trades = []
    for key, raw in sorted(packets.unique(fills).items()):
        sid = raw["security_id"]
        order = by_order[key]
        try:
            q = int(raw["archived_fill"])
            submitted = int(order["signed_order"])
            opening = int(order["held_at_signal"])
            price = ledger.money(raw["fill_price_usd"]) if raw["fill_price_usd"] not in ("", "UNKNOWN") else None
            fee = ledger.money(raw["commission_usd"])
            limit = ledger.money(order["order_limit_usd"])
        except (ValueError, TypeError, ZeroDivisionError) as exc:
            status = "UNKNOWN" if any(raw[f] in ("", "UNKNOWN") for f in ("archived_fill", "commission_usd")) else "STOP"
            raise ledger.LedgerError(status, "execution", "unproved_or_invalid_fill_amount",
                                     security_id=sid, **window.key) from exc
        require(opening == held.get(sid, 0), window, "packet", "held_at_signal_mismatch", security_id=sid)
        require(limit > 0 and (limit * 100).denominator == 1, window, "packet",
                "limit_outside_cent_grid", security_id=sid)
        require(not q or price is not None, window, "execution", "unproved_fill_price", "UNKNOWN", security_id=sid)
        trades.append(ledger.Trade(*key, submitted, q, price, fee, limit))
    return tuple(trades)


def admitted_closes(window, day):
    prices, blocked, seen = {}, {}, set()
    for row in day.closes:
        key = dict(date=day.date, security_id=row.security_id)
        require(row.security_id and (row.signal, row.date) == (window.signal, day.date),
                window, "price_input", "price_key_outside_window", **key)
        require(row.security_id not in seen and row.status in ("PASS", "STOP", "UNKNOWN"), window, "price_input",
                "duplicate_or_invalid_price_status", **key)
        seen.add(row.security_id)
        if row.status != "PASS":
            blocked[row.security_id] = dict(status=row.status, action="price_input", reason=row.reason or "price_unproved",
                                           **window.key, **key)
            continue
        try:
            price = ledger.money(row.usd)
        except (ValueError, TypeError, ZeroDivisionError) as exc:
            raise ledger.LedgerError("STOP", "price_input", "invalid_admitted_close", **window.key, **key) from exc
        require(price > 0, window, "price_input", "invalid_admitted_close", **key)
        prices[row.security_id] = price
    return prices, blocked


def decision_input(state, daily, signal_data, closes=None):
    """Передать состояние R26 в обычный контракт Sol 1"""
    state_row = dict(zip(ledger.STATE_FIELDS, map(ledger.text, (
        state.model, state.as_of, daily.nav, daily.settled, daily.unsettled, daily.rights,
    ))))
    positions = [dict(model=state.model, signal=state.as_of, security_id=sid, held_shares=str(q))
                 for sid, q in state.positions]
    result = decision.prepare(
        state_row, positions, inventory_complete=state.complete, inventory_as_of_utc=state.as_of + "T23:00:00+00:00",
        window=signal_data.window, universe=signal_data.universe, marks=signal_data.marks,
    )
    if closes is not None:
        for row in result.holdings:
            sid = row["security_id"]
            ledger.require(not int(row["held_shares"]) or closes.get(sid) == ledger.money(row["mark_usd"]),
                           "next_signal", "closing_price_differs_from_signal", model=state.model,
                           signal=state.as_of, security_id=sid)
    return result


def normalized_error(exc, window):
    if isinstance(exc, ledger.LedgerError):
        return {**window.key, **exc.issue}
    key = dict(zip(("model", "signal", "security_id"), exc.key))
    return {**window.key, **key, "action": "next_signal", "status": exc.status, "reason": str(exc)}


def execute_window(window, calendar, snapshot, files, trust, sessions, *, through=None, next_signal=None):
    """Провести окно только по переданным данным и вернуть новый снимок с хешем"""
    end = window.boundary
    last = end if through is None else through
    require(all(map(ledger.valid_day, (window.signal, window.execution, end, last))) and
            START <= window.signal < window.execution <= last <= end <= END and
            window.execution == calendar.next_open(window.signal) and {end, last} <= set(calendar.sessions) and
            window.boundary_type == ("END" if end == END else "SIGNAL") and window.mode in ledger.MODES,
            window, "window", "window_schedule")
    check_digest(trust.snapshot, window, "snapshot")
    require(isinstance(snapshot, dict), window, "checkpoint", "unproved_snapshot", "UNKNOWN")
    try:
        state = ledger.restore(snapshot, calendar, expected_sha256=trust.snapshot)
    except ledger.LedgerError as exc:
        raise ledger.LedgerError(**normalized_error(exc, window)) from exc
    require((state.model, state.as_of, state.mode) == (window.model, window.signal, window.mode),
            window, "checkpoint", "snapshot_book_date_or_mode")
    trades = bind_trades(window, files, trust, dict(state.positions))
    expected = tuple(d for d in calendar.sessions if window.signal < d <= last)
    days = tuple(sessions)
    supplied = tuple(day.date for day in days)
    if supplied != expected:
        absent = set(expected) - set(supplied)
        require(False, window, "session", "missing_or_wrong_sessions",
                "UNKNOWN" if absent and len(supplied) == len(set(supplied)) and set(supplied) <= set(expected) else "STOP",
                date=min(absent) if absent else last)
    at_handoff = last == end and window.boundary_type == "SIGNAL"
    require(next_signal is None or at_handoff, window, "next_signal", "next_input_outside_signal")
    daily, notes, closes = [], [], {}
    for day in days:
        closes, blocked = admitted_closes(window, day)
        today_trades = trades if day.date == window.execution else ()
        for t in today_trades:
            if not t.shares:
                continue
            if t.security_id in blocked:
                raise ledger.LedgerError(**{**blocked[t.security_id], "action": "execution_price"})
            require(t.security_id in closes, window, "execution_price", "unproved_execution_close", "UNKNOWN",
                    date=day.date, security_id=t.security_id)
            require(t.price == closes[t.security_id], window, "execution_price", "fill_close_mismatch",
                    date=day.date, security_id=t.security_id)
        item = ledger.Session(day.date, today_trades, day.events, closes, day.certified, day.off_session_payments)
        try:
            result = ledger.advance(state, calendar, item)
        except ledger.LedgerError as exc:
            detail = normalized_error(exc, window)
            sid = detail.get("security_id")
            if detail["reason"] == "unproved_close" and sid in blocked:
                detail = {**blocked[sid], "action": "valuation"}
            raise ledger.LedgerError(**detail) from exc
        state = result.state
        daily.append(result.valuation)
        notes.extend({**window.key, **r} for r in result.issues)
        notes.extend(blocked.values())

    successor = None
    if at_handoff:
        try:
            require(next_signal is not None, window, "next_signal", "unproved_next_signal", "UNKNOWN", date=end)
            require((next_signal.window.get("signal"), next_signal.window.get("execution")) ==
                    (end, calendar.next_open(end)), window, "next_signal", "wrong_next_signal_or_session", date=end)
            successor = decision_input(state, daily[-1], next_signal, closes)
        except (decision.Refusal, ledger.LedgerError) as exc:
            notes.append(normalized_error(exc, window))

    checkpoint = ledger.snapshot(state)
    finished = tuple(daily[-1:] if last == end and window.boundary_type == "END" else daily)
    return WindowResult(finished, checkpoint, checkpoint["sha256"], successor, tuple(notes), len(daily))
