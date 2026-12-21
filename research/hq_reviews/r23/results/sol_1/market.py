"""Проверка подготовленных заявок и снимков одного выпуска R23"""

import csv
import itertools
import json
import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


SYMBOLS = ("AMZN", "INTC", "MSFT")
NS = 10**9
SIGNALS = range(36000, 55801, 1800)
DELAYS = (0, 100, 1000)
SIZES = (100, 500, 2000, 10000)
LIMITS = (0, 10, 100)

SIDES = ("BUY", "SELL")
MS_NS = 10**6
PS_PER_NS = 1000
MAX_AGE_PS = 60 * NS * PS_PER_NS
MAX_BOOK_PRICE = 9999999999
GRID = tuple(itertools.product(SIGNALS, SIDES, SIZES, LIMITS, DELAYS))
SIGNAL_BOUNDS = frozenset(sec * NS for sec in SIGNALS)
BOUNDS = frozenset(t + delay * MS_NS for t, delay in itertools.product(SIGNAL_BOUNDS, DELAYS))
ORDER_FIELDS = (
    "case_id", "order_id", "symbol", "signal_ns", "arrival_ns", "delay_ms", "side", "shares", "offset_bp",
    "limit_1e4",
)
SNAPSHOT_FIELDS = {
    "symbol", "bound_ns", "row", "time_ps", "age_ps", "asks", "bids", "status", "reason",
}
UNAVAILABLE_REASONS = ("NO_PREVIOUS", "HALTED", "STALE", "EMPTY_SIDE", "LOCKED_OR_CROSSED")
Levels = tuple[tuple[int, int], ...]


class ContractError(ValueError):
    def __init__(self, key: str, reason: str):
        self.key = key
        self.reason = reason
        super().__init__(f"{key} - {reason}")


@dataclass(frozen=True, slots=True)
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


@dataclass(frozen=True, slots=True)
class Snapshot:
    symbol: str
    bound_ns: int
    row: int | None
    time_ps: int | None
    age_ps: int | None
    asks: Levels
    bids: Levels
    status: str
    reason: str


def _levels(values: object, key: str, side: str) -> Levels:
    if not isinstance(values, list) or len(values) > 10:
        raise ContractError(key, f"{side} - ожидается список не более 10 уровней")
    levels: list[tuple[int, int]] = []
    direction = 1 if side == "asks" else -1
    for level in values:
        if not isinstance(level, list) or len(level) != 2 or any(type(x) is not int for x in level):
            raise ContractError(key, f"{side} - уровень должен содержать целую цену и количество")
        price, amount = level
        if not 0 < price < MAX_BOOK_PRICE or amount <= 0:
            raise ContractError(key, f"{side} - недопустимая цена или количество")
        if levels and direction * (price - levels[-1][0]) <= 0:
            raise ContractError(key, f"{side} - нарушен порядок уровней")
        levels.append((price, amount))
    return tuple(levels)


def _unique_json(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("повторено поле JSON")
    return result


def _snapshot(record: object, symbol: str, line: int) -> Snapshot:
    file_key = f"{symbol}/snapshots.jsonl:{line}"
    if not isinstance(record, dict) or record.keys() != SNAPSHOT_FIELDS:
        raise ContractError(file_key, "неверная форма снимка")
    bound = record["bound_ns"]
    if record["symbol"] != symbol or type(bound) is not int or bound not in BOUNDS:
        raise ContractError(file_key, "неверный выпуск или граница снимка")
    key = f"{symbol}/{bound}"
    status, reason = record["status"], record["reason"]
    if (status, reason) != ("OK", "") and not (status == "UNKNOWN" and reason in UNAVAILABLE_REASONS):
        raise ContractError(key, "неверный статус или причина снимка")
    asks = _levels(record["asks"], key, "asks")
    bids = _levels(record["bids"], key, "bids")
    if status == "OK" and (not asks or not bids or bids[0][0] >= asks[0][0]):
        raise ContractError(key, "OK требует непустые непересеченные стороны")
    if status == "UNKNOWN" and (asks or bids):
        raise ContractError(key, "у недоступного снимка заполнены уровни")

    row, timestamp, age = record["row"], record["time_ps"], record["age_ps"]
    if reason == "NO_PREVIOUS":
        if (row, timestamp, age) != (None, None, None):
            raise ContractError(key, "NO_PREVIOUS требует пустые номер и время строки")
    else:
        if (any(type(x) is not int for x in (row, timestamp, age))
                or row < 1 or not 0 <= timestamp < bound * PS_PER_NS
                or age != bound * PS_PER_NS - timestamp):
            raise ContractError(key, "неверный номер строки, время или возраст снимка")
        if reason != "HALTED" and (age > MAX_AGE_PS) != (reason == "STALE"):
            raise ContractError(key, "статус не согласован с возрастом снимка")
    return Snapshot(symbol, bound, row, timestamp, age, asks, bids, status, reason)


def _check_snapshots(snapshots: dict[int, Snapshot], symbol: str):
    ordered = [snapshots[bound] for bound in sorted(snapshots)]
    known_books = {}
    for snapshot in ordered:
        if snapshot.status == "OK":
            book = snapshot.asks, snapshot.bids
            if known_books.setdefault(snapshot.row, book) != book:
                raise ContractError(f"{symbol}/{snapshot.bound_ns}", "разные уровни для одной строки снимка")
    for previous, current in itertools.pairwise(ordered):
        key = f"{symbol}/{current.bound_ns}"
        if current.row is None:
            if previous.row is not None:
                raise ContractError(key, "нарушен порядок строк или времени снимков")
            continue
        if previous.row is not None and current.row < previous.row:
            raise ContractError(key, "нарушен порядок строк или времени снимков")
        if current.row != previous.row:
            assert current.time_ps is not None
            if current.time_ps < previous.bound_ns * PS_PER_NS:
                raise ContractError(key, "новая строка уже была доступна на предыдущей границе")
            continue
        if current.time_ps != previous.time_ps:
            raise ContractError(key, "номер строки не согласован с временем сообщения")
        before = previous.status, previous.reason
        after = current.status, current.reason
        ages_out = after == ("UNKNOWN", "STALE") and (
            previous.status == "OK" or previous.reason in ("EMPTY_SIDE", "LOCKED_OR_CROSSED")
        )
        if before != after and not ages_out:
            raise ContractError(key, "смена статуса без новой строки снимка")


def read_snapshots(path: Path, symbol: str) -> dict[int, Snapshot]:
    snapshots = {}
    file_key = f"{symbol}/snapshots.jsonl"
    try:
        with path.open(encoding="utf-8") as stream:
            for line, raw in enumerate(stream, 1):
                try:
                    record = json.loads(raw, object_pairs_hook=_unique_json)
                except ValueError as err:
                    raise ContractError(f"{file_key}:{line}", f"неверная запись JSON - {err}") from None
                snapshot = _snapshot(record, symbol, line)
                if snapshot.bound_ns in snapshots:
                    raise ContractError(f"{symbol}/{snapshot.bound_ns}", "повторена граница снимка")
                snapshots[snapshot.bound_ns] = snapshot
    except (OSError, UnicodeError) as err:
        raise ContractError(file_key, f"невозможно прочитать файл - {type(err).__name__}") from None
    _check_snapshots(snapshots, symbol)
    return snapshots


def _integer(raw: str, field: str, key: str) -> int:
    if raw.isascii() and raw.isdecimal():
        try:
            return int(raw)
        except ValueError:
            pass
    raise ContractError(key, f"{field} - ожидается неотрицательное целое")


def _limit(order: Order, signal: Snapshot) -> int:
    if order.side == "BUY":
        cents = Fraction(signal.asks[0][0], 100) * Fraction(10000 + order.offset_bp, 10000)
        return math.floor(cents) * 100
    cents = Fraction(signal.bids[0][0], 100) * Fraction(10000 - order.offset_bp, 10000)
    return math.ceil(cents) * 100


def _order(fields: dict[str, str], symbol: str, line: int) -> Order:
    case_id, order_id, side = (fields[name] for name in ("case_id", "order_id", "side"))
    key = case_id or f"{symbol}/orders.csv:{line}"
    signal, arrival, delay, shares, offset = (
        _integer(fields[field], field, key)
        for field in ("signal_ns", "arrival_ns", "delay_ms", "shares", "offset_bp")
    )
    if (fields["symbol"] != symbol or signal not in SIGNAL_BOUNDS or side not in SIDES
            or shares not in SIZES or offset not in LIMITS or delay not in DELAYS
            or arrival != signal + delay * MS_NS):
        raise ContractError(key, "заявка вне сетки сигнала, прихода, стороны, размера или отступа")
    expected_order = f"{symbol}-{signal // NS}-{side}-{shares}-{offset}"
    if order_id != expected_order or case_id != f"{expected_order}-{delay}":
        raise ContractError(key, "неверный order_id или case_id")
    raw_limit = fields["limit_1e4"]
    limit = _integer(raw_limit, "limit_1e4", key) if raw_limit else None
    if limit is not None and limit % 100:
        raise ContractError(key, "лимит должен быть кратным центу")
    return Order(case_id, order_id, symbol, signal, arrival, delay, side, shares, offset, limit)


def _read_orders(path: Path, symbol: str, snapshots: dict[int, Snapshot]) -> tuple[Order, ...]:
    orders = {}
    limits = {}
    file_key = f"{symbol}/orders.csv"
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            if tuple(next(reader, ())) != ORDER_FIELDS:
                raise ContractError(file_key, "неверный заголовок")
            for row in reader:
                if len(row) != len(ORDER_FIELDS):
                    raise ContractError(f"{file_key}:{reader.line_num}", "неверное число полей")
                order = _order(dict(zip(ORDER_FIELDS, row)), symbol, reader.line_num)
                key = order.case_id
                if key in orders:
                    raise ContractError(key, "повторен ключ заявки")
                if limits.setdefault(order.order_id, order.limit_1e4) != order.limit_1e4:
                    raise ContractError(key, "лимит меняется между задержками")
                signal = snapshots.get(order.signal_ns)
                if signal is not None and signal.status == "OK" and order.limit_1e4 != _limit(order, signal):
                    raise ContractError(key, "лимит не совпадает с расчетом по снимку на сигнале")
                orders[key] = order
    except (OSError, UnicodeError, csv.Error) as err:
        raise ContractError(file_key, f"невозможно прочитать файл - {type(err).__name__}") from None

    expected = {f"{symbol}-{sec}-{side}-{shares}-{offset}-{delay}" for sec, side, shares, offset, delay in GRID}
    missing = expected.difference(orders)
    if missing:
        raise ContractError(min(missing), f"в сетке {len(orders)} из {len(expected)} вариантов")
    return tuple(orders[key] for key in sorted(orders))


def load_symbol(source: Path, symbol: str) -> tuple[tuple[Order, ...], dict[int, Snapshot]]:
    if symbol not in SYMBOLS:
        raise ContractError(symbol, "выпуск не входит в постановку R23")
    folder = source / symbol
    snapshots = read_snapshots(folder / "snapshots.jsonl", symbol)
    return _read_orders(folder / "orders.csv", symbol, snapshots), snapshots
