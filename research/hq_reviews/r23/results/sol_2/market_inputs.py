"""Проверка подготовленных входов R23 и восстановление ожидаемой сетки"""

import csv
import json
from dataclasses import dataclass, replace, fields
from itertools import pairwise, product
from pathlib import Path


SYMBOLS = ("AMZN", "INTC", "MSFT")
SIGNALS = range(36000, 55801, 1800)
SIDES = ("BUY", "SELL")
SHARES = (100, 500, 2000, 10000)
OFFSETS = (0, 10, 100)
DELAYS = (0, 100, 1000)
NS = 10**9
PS_PER_NS = 1000
MAX_AGE_PS = 60 * NS * PS_PER_NS
MISSING_PRICE = 9999999999
BOUNDS = frozenset(sec * NS + delay * 10**6 for sec, delay in product(SIGNALS, DELAYS))
ORDERS_FILE = "orders.csv"
SNAPSHOTS_FILE = "snapshots.jsonl"


@dataclass(frozen=True)
class Order:
    case_id: str
    order_id: str
    symbol: str
    signal_ns: int
    arrival_ns: int
    delay_ms: int
    side: str
    shares: int
    offset_bp: int
    limit_1e4: int | None


@dataclass(frozen=True)
class Snapshot:
    symbol: str
    bound_ns: int
    row: int | None
    time_ps: int | None
    age_ps: int | None
    asks: tuple[tuple[int, int], ...]
    bids: tuple[tuple[int, int], ...]
    status: str
    reason: str


@dataclass(frozen=True)
class Case:
    order: Order
    signal: Snapshot | None
    arrival: Snapshot | None


ORDER_FIELDS = tuple(field.name for field in fields(Order))
SNAPSHOT_FIELDS = frozenset(field.name for field in fields(Snapshot))


def _grid(symbol):
    orders = {}
    for sec, side, shares, offset, delay in product(SIGNALS, SIDES, SHARES, OFFSETS, DELAYS):
        order_id = f"{symbol}-{sec}-{side}-{shares}-{offset}"
        case_id = f"{order_id}-{delay}"
        signal = sec * NS
        orders[case_id] = Order(case_id, order_id, symbol, signal, signal + delay * 10**6,
                                delay, side, shares, offset, None)
    return orders


def _stop(issues, source, symbol, reason, **key):
    issues.append({"status": "STOP", "source": source, "key": {"symbol": symbol, **key},
                   "reason": reason})


def _missing(issues, source, symbol, key_name, absent):
    if len(absent) == 1:
        _stop(issues, source, symbol, "missing_key", **{key_name: next(iter(absent))})
    elif absent:
        _stop(issues, source, symbol, "missing_keys", count=len(absent))


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _levels(data, direction):
    _require(isinstance(data, list) and 1 <= len(data) <= 10, "level_count")
    levels = []
    for level in data:
        _require(isinstance(level, list) and len(level) == 2, "level_schema")
        price, quantity = level
        _require(type(price) is int and 0 < price < MISSING_PRICE, "level_price")
        _require(type(quantity) is int and quantity > 0, "level_quantity")
        if levels:
            _require(direction * (price - levels[-1][0]) > 0, "level_order")
        levels.append((price, quantity))
    return tuple(levels)


def _snapshot(data, symbol, bound):
    _require(data.keys() == SNAPSHOT_FIELDS and data["symbol"] == symbol, "snapshot_schema")
    row, timestamp, age = data["row"], data["time_ps"], data["age_ps"]
    status, reason = data["status"], data["reason"]
    _require(status in ("OK", "UNKNOWN"), "snapshot_status")
    if status == "UNKNOWN":
        _require(data["asks"] == [] and data["bids"] == [], "unknown_book")
        if reason == "NO_PREVIOUS":
            _require(row is None and timestamp is None and age is None, "no_previous_fields")
            return Snapshot(symbol, bound, None, None, None, (), (), status, reason)
    _require(type(row) is int and row > 0, "snapshot_row")
    boundary_ps = bound * PS_PER_NS
    _require(type(timestamp) is int and 0 <= timestamp < boundary_ps, "snapshot_time")
    _require(type(age) is int and age == boundary_ps - timestamp, "snapshot_age")
    if status == "OK":
        _require(reason == "" and age <= MAX_AGE_PS, "ok_snapshot_reason_or_age")
        asks = _levels(data["asks"], 1)
        bids = _levels(data["bids"], -1)
        _require(bids[0][0] < asks[0][0], "locked_or_crossed_book")
        return Snapshot(symbol, bound, row, timestamp, age, asks, bids, status, reason)
    if reason == "STALE":
        _require(age > MAX_AGE_PS, "stale_snapshot_age")
    elif reason in ("EMPTY_SIDE", "LOCKED_OR_CROSSED"):
        _require(age <= MAX_AGE_PS, "unknown_snapshot_age")
    else:
        _require(reason == "HALTED", "unknown_snapshot_reason")
    return Snapshot(symbol, bound, row, timestamp, age, (), (), status, reason)


class _JsonObject(dict):
    def __init__(self, pairs):
        super().__init__(pairs)
        self.duplicated_fields = set()
        seen = set()
        for key, _ in pairs:
            if key in seen:
                self.duplicated_fields.add(key)
            seen.add(key)


def _nonfinite_json(_):
    raise ValueError("nonfinite_json")


def _ordered_snapshots(previous, current):
    if previous.row is None:
        return current.row is None or current.time_ps >= previous.bound_ns * PS_PER_NS
    if current.row is None or current.row < previous.row:
        return False
    if current.row > previous.row:
        return current.time_ps >= previous.bound_ns * PS_PER_NS
    if current.time_ps != previous.time_ps:
        return False
    if current.age_ps > MAX_AGE_PS and previous.reason != "HALTED":
        return current.reason == "STALE"
    return (
        (current.status, current.reason) == (previous.status, previous.reason)
        and (current.asks, current.bids) == (previous.asks, previous.bids)
    )


def _load_snapshots(folder, symbol, issues):
    seen, snapshots = set(), {}
    unindexed = False
    try:
        with (folder / SNAPSHOTS_FILE).open("rb") as stream:
            for line_number, line in enumerate(stream, 1):
                try:
                    data = json.loads(line.decode("utf-8"), object_pairs_hook=_JsonObject,
                                      parse_constant=_nonfinite_json)
                except (ValueError, RecursionError):
                    _stop(issues, SNAPSHOTS_FILE, symbol, "malformed_json", line=line_number)
                    unindexed = True
                    continue
                bound = data.get("bound_ns") if isinstance(data, _JsonObject) else None
                if type(bound) is not int or "bound_ns" in data.duplicated_fields:
                    _stop(issues, SNAPSHOTS_FILE, symbol, "malformed_key", line=line_number)
                    unindexed = True
                    continue
                if bound not in BOUNDS:
                    _stop(issues, SNAPSHOTS_FILE, symbol, "unexpected_key", line=line_number)
                    continue
                if bound in seen:
                    _stop(issues, SNAPSHOTS_FILE, symbol, "duplicate_key", bound_ns=bound)
                    snapshots.pop(bound, None)
                    continue
                seen.add(bound)
                if data.duplicated_fields:
                    _stop(issues, SNAPSHOTS_FILE, symbol, "duplicate_field", bound_ns=bound)
                    continue
                try:
                    snapshots[bound] = _snapshot(data, symbol, bound)
                except ValueError as exc:
                    _stop(issues, SNAPSHOTS_FILE, symbol, str(exc), bound_ns=bound)
    except OSError:
        _stop(issues, SNAPSHOTS_FILE, symbol, "unreadable_file")
        return {}
    if unindexed:
        return {}
    _missing(issues, SNAPSHOTS_FILE, symbol, "bound_ns", BOUNDS - seen)
    for previous, current in pairwise(snapshots[bound] for bound in sorted(snapshots)):
        if not _ordered_snapshots(previous, current):
            _stop(issues, SNAPSHOTS_FILE, symbol, "snapshot_chronology",
                  bound_ns=current.bound_ns, previous_bound_ns=previous.bound_ns)
            return {}
    return snapshots


def _declared_limit(data, order):
    _require(len(data) == len(ORDER_FIELDS), "order_schema")
    for field, raw in zip(ORDER_FIELDS[:-1], data[:-1]):
        value = getattr(order, field)
        if isinstance(value, int):
            _require(raw.isascii() and raw.isdecimal() and int(raw) == value, "order_grid")
        else:
            _require(raw == value, "order_grid")
    raw = data[-1]
    if raw == "":
        return None
    _require(raw.isascii() and raw.isdecimal(), "order_limit_format")
    return int(raw)


def _load_orders(folder, symbol, expected, issues):
    seen, limits = set(), {}
    unindexed = False
    try:
        with (folder / ORDERS_FILE).open(encoding="utf-8", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            if tuple(next(rows, ())) != ORDER_FIELDS:
                _stop(issues, ORDERS_FILE, symbol, "order_header")
                return {}
            for data in rows:
                if not data or not data[0]:
                    _stop(issues, ORDERS_FILE, symbol, "malformed_key", line=rows.line_num)
                    unindexed = True
                    continue
                case_id = data[0]
                if case_id not in expected:
                    _stop(issues, ORDERS_FILE, symbol, "unexpected_key", line=rows.line_num)
                    continue
                if case_id in seen:
                    _stop(issues, ORDERS_FILE, symbol, "duplicate_key", case_id=case_id)
                    limits.pop(case_id, None)
                    continue
                seen.add(case_id)
                try:
                    limits[case_id] = _declared_limit(data, expected[case_id])
                except ValueError as exc:
                    reason = str(exc)
                    if reason not in ("order_schema", "order_grid", "order_limit_format"):
                        reason = "order_integer_format"
                    _stop(issues, ORDERS_FILE, symbol, reason, case_id=case_id)
    except (OSError, UnicodeError, csv.Error):
        _stop(issues, ORDERS_FILE, symbol, "unreadable_file")
        return {}
    if unindexed:
        return {}
    _missing(issues, ORDERS_FILE, symbol, "case_id", expected.keys() - seen)
    return limits


def _verified_limit(order, signal):
    if signal.status == "UNKNOWN":
        return None
    if order.side == "BUY":
        return signal.asks[0][0] * (10000 + order.offset_bp) // 1000000 * 100
    return (signal.bids[0][0] * (10000 - order.offset_bp) + 999999) // 1000000 * 100


def load(directory: Path) -> tuple[list[Case], list[dict]]:
    """Вернуть все ожидаемые заявки и диагностику целостности выпуска"""
    cases, issues = [], []
    for symbol in SYMBOLS:
        expected = _grid(symbol)
        folder = directory / symbol
        if not folder.is_dir():
            _stop(issues, "input", symbol, "missing_symbol")
            cases.extend(Case(order, None, None) for order in expected.values())
            continue
        snapshots = _load_snapshots(folder, symbol, issues)
        limits = _load_orders(folder, symbol, expected, issues)
        for case_id, order in expected.items():
            if case_id not in limits:
                cases.append(Case(order, None, None))
                continue
            signal = snapshots.get(order.signal_ns)
            arrival = snapshots.get(order.arrival_ns)
            limit = _verified_limit(order, signal) if signal is not None else None
            if signal is not None and limits[case_id] != limit:
                _stop(issues, ORDERS_FILE, symbol, "order_limit_mismatch", case_id=case_id)
                cases.append(Case(order, None, None))
                continue
            cases.append(Case(replace(order, limit_1e4=limit), signal, arrival))
    return sorted(cases, key=lambda case: case.order.case_id), issues
