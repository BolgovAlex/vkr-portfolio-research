"""Проверка полноты заявок и сверка счета при исполнении по Close"""

import csv
from dataclasses import dataclass
from fractions import Fraction as F
from pathlib import Path


MODELS = ("H", "B", "M")
DATES = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
RATE = F(3, 10_000)

_PACKET = ("model", "signal", "execution")
_POSITION = (*_PACKET, "security_id", "held", "close_usd")
_HEADERS = {
    "orders.csv": (*_POSITION, "side", "qty", "limit_usd", "archive_fee_usd"),
    "accounts.csv": (
        *_PACKET, "orders", "signal_nav_usd", "signal_cash_usd", "reserved_usd",
        "payment_after_trades_usd", "closing_rights_usd", "archive_cash_usd",
        "archive_pending_usd", "archive_equity_usd", "archive_fee_usd", "archive_nav_usd",
    ),
    "positions.csv": (*_POSITION, "signal_mark_usd"),
}
_COUNTS = {
    "2019-12-31": {"orders.csv": 30, "accounts.csv": 3, "positions.csv": 48},
    "2020-01-31": {"orders.csv": 37, "accounts.csv": 3, "positions.csv": 58},
}
_DIRECTION = {"BUY": 1, "SELL": -1}

ZERO_FIELDS = (
    *_PACKET, "orders", "signal_nav_usd", "signal_cash_usd", "signal_equity_usd",
    "implied_signal_rights_usd", "reserved_usd", "spent_usd",
    "payment_after_trades_usd", "closing_rights_usd", "computed_cash_usd",
    "computed_pending_usd", "computed_equity_usd", "computed_fee_usd",
    "computed_nav_usd", "archive_nav_usd",
)


class ContractError(ValueError):
    def __init__(self, key: str, reason: str):
        self.key = key
        self.reason = reason
        super().__init__(f"{key} - {reason}")


@dataclass(frozen=True)
class Pool:
    execution: str
    security_id: str
    side: str
    close: F
    limit: F
    qty: dict[str, int]

    @property
    def key(self) -> tuple[str, str, str]:
        return self.execution, self.security_id, self.side

    @property
    def direction(self) -> int:
        return _DIRECTION[self.side]

    @property
    def capacity(self) -> int:
        return max(self.qty.values())


_Row = dict[str, str]
_ZeroRow = dict[str, str | int | F]


@dataclass(frozen=True)
class Session:
    signal: str
    execution: str
    pools: tuple[Pool, ...]
    nav: dict[str, F]
    zero_rows: tuple[_ZeroRow, ...]


@dataclass(frozen=True)
class _Tables:
    rows: dict[str, dict[str, list[_Row]]]
    errors: dict[str, ContractError]


@dataclass
class _Ledger:
    orders: int = 0
    signal_equity: F = F(0)
    equity: F = F(0)
    reserve: F = F(0)
    buy_spend: F = F(0)
    pending: F = F(0)
    fee: F = F(0)


def _require(condition: bool, key: str, reason: str) -> None:
    if not condition:
        raise ContractError(key, reason)


def _match(actual: object, expected: object, key: str, field: str) -> None:
    _require(actual == expected, key, f"{field}: получено {actual}, ожидалось {expected}")


def load_tables(source: Path) -> _Tables:
    """Читает только три разрешенные таблицы, разделяя ошибки строк по датам"""
    tables = _Tables({name: {signal: [] for signal in DATES} for name in _HEADERS}, {})
    signal_for_execution = {execution: signal for signal, execution in DATES.items()}
    for name, header in _HEADERS.items():
        signal_column = header.index("signal")
        execution_column = header.index("execution")
        try:
            with (source / name).open(encoding="utf-8", newline="") as stream:
                reader = csv.reader(stream, strict=True)
                _match(tuple(next(reader, [])), header, name, "заголовок")
                for values in reader:
                    key = f"{name}:{reader.line_num}"
                    _require(len(values) > signal_column, key, "в строке отсутствует signal")
                    signal = values[signal_column]
                    if signal not in DATES:
                        reason = f"недопустимый signal {signal!r}"
                        execution = values[execution_column] if len(values) > execution_column else ""
                        affected_signal = signal_for_execution.get(execution)
                        _require(affected_signal is not None, key, reason)
                        tables.errors.setdefault(affected_signal, ContractError(key, reason))
                        continue
                    if len(values) != len(header):
                        tables.errors.setdefault(signal, ContractError(
                            key, f"ожидалось {len(header)} столбцов, получено {len(values)}",
                        ))
                        continue
                    tables.rows[name][signal].append(dict(zip(header, values, strict=True)))
        except (OSError, UnicodeError, csv.Error) as exc:
            raise ContractError(name, f"ошибка чтения CSV: {exc}") from exc
    return tables


def _rows(
    tables: _Tables, name: str, signal: str,
) -> dict[tuple[str, ...], _Row]:
    result = {}
    for row in tables.rows[name][signal]:
        model = row["model"]
        identity = (model, row["security_id"]) if "security_id" in row else (model,)
        key = "/".join((name, signal, *identity))
        _require(model in MODELS, key, "неизвестная модель")
        _match(row["execution"], DATES[signal], key, "execution")
        if "security_id" in row:
            sid = row["security_id"]
            _require(bool(sid) and sid == sid.strip(), key, "недопустимый security_id")
        _require(identity not in result, key, "повтор ключа")
        result[identity] = row
    _match(len(result), _COUNTS[signal][name], f"{name}/{signal}", "число строк")
    return result


def _count(row: _Row, field: str, key: str) -> int:
    value = row[field]
    _require(value.isascii() and value.isdecimal(), key, f"{field}: целое число >= 0")
    try:
        return int(value)
    except ValueError as exc:
        raise ContractError(key, f"{field}: {exc}") from exc


def _amount(row: _Row, field: str, key: str) -> F:
    try:
        return F(row[field])
    except (ValueError, ZeroDivisionError) as exc:
        raise ContractError(key, f"{field}: недопустимая сумма {row[field]!r}") from exc


def _positions(
    rows: dict[tuple[str, ...], _Row], execution: str, ledgers: dict[str, _Ledger],
) -> dict[tuple[str, str], tuple[int, F]]:
    positions = {}
    closes = {}
    for (model, sid), row in rows.items():
        key = f"positions.csv/{execution}/{sid}/{model}"
        held = _count(row, "held", key)
        close = _amount(row, "close_usd", key)
        mark = _amount(row, "signal_mark_usd", key)
        _require(close > 0 and mark >= 0 and (mark > 0 or held == 0), key,
                 "недопустимые оценки позиции")
        _match(close, closes.setdefault(sid, close), key, "общий Close")
        positions[model, sid] = held, close
        ledgers[model].signal_equity += held * mark
        ledgers[model].equity += held * close
    return positions


def _orders(
    rows: dict[tuple[str, ...], _Row], execution: str,
    positions: dict[tuple[str, str], tuple[int, F]], ledgers: dict[str, _Ledger],
) -> dict[tuple[str, str, str], Pool]:
    pools = {}
    for (model, sid), row in rows.items():
        side = row["side"]
        key = f"orders.csv/{execution}/{sid}/{side}/{model}"
        _require(side in _DIRECTION, key, "недопустимая сторона")
        _require((model, sid) in positions, key, "отсутствует исходная позиция")
        held, close = positions[model, sid]
        _match(_count(row, "held", key), held, key, "held")
        _match(_amount(row, "close_usd", key), close, key, "close_usd")
        limit = _amount(row, "limit_usd", key)
        qty = _count(row, "qty", key)
        direction = _DIRECTION[side]
        _require(qty > 0 and limit > 0 and direction * (limit - close) >= 0, key,
                 "недопустимый размер или лимит")
        _require(held + direction * qty >= 0, key, "продажа превышает остаток акций")
        pool = pools.setdefault((execution, sid, side), Pool(execution, sid, side, close, limit, {}))
        _match((close, limit), (pool.close, pool.limit), key, "общие C и L")
        pool.qty[model] = qty

        gross = qty * close
        fee = gross * RATE
        _match(fee, _amount(row, "archive_fee_usd", key), key, "archive_fee_usd")
        ledger = ledgers[model]
        ledger.orders += 1
        ledger.fee += fee
        ledger.equity += direction * gross
        if direction == 1:
            ledger.reserve += qty * limit * (1 + RATE)
            ledger.buy_spend += gross + fee
        else:
            ledger.pending += gross - fee
    return pools


def _zero(account: _Row, ledger: _Ledger) -> tuple[F, _ZeroRow]:
    model, signal, execution = (account[field] for field in _PACKET)
    key = f"accounts.csv/{signal}/{model}"
    _match(ledger.orders, _count(account, "orders", key), key, "orders")
    nav0 = _amount(account, "signal_nav_usd", key)
    start = _amount(account, "signal_cash_usd", key)
    payment = _amount(account, "payment_after_trades_usd", key)
    rights = _amount(account, "closing_rights_usd", key)
    signal_rights = nav0 - start - ledger.signal_equity
    _require(nav0 > 0 and signal_rights >= 0, key, "несогласованный NAV на сигнале")
    _require(payment >= 0 and rights >= 0, key, "отрицательная выплата или права")
    _match(ledger.reserve, _amount(account, "reserved_usd", key), key, "reserved_usd")
    _require(ledger.buy_spend <= ledger.reserve <= start, key, "покупки не обеспечены кассой")

    cash = start - ledger.buy_spend + payment
    nav = cash + ledger.pending + ledger.equity + rights
    archive_nav = _amount(account, "archive_nav_usd", key)
    for field, computed in (
        ("archive_cash_usd", cash),
        ("archive_pending_usd", ledger.pending),
        ("archive_equity_usd", ledger.equity),
        ("archive_fee_usd", ledger.fee),
    ):
        _match(computed, _amount(account, field, key), key, field)
    _match(nav, archive_nav, key, "archive_nav_usd")
    return nav0, dict(
        model=model, signal=signal, execution=execution, orders=ledger.orders,
        signal_nav_usd=nav0, signal_cash_usd=start, signal_equity_usd=ledger.signal_equity,
        implied_signal_rights_usd=signal_rights, reserved_usd=ledger.reserve,
        spent_usd=ledger.buy_spend, payment_after_trades_usd=payment,
        closing_rights_usd=rights, computed_cash_usd=cash,
        computed_pending_usd=ledger.pending, computed_equity_usd=ledger.equity,
        computed_fee_usd=ledger.fee, computed_nav_usd=nav, archive_nav_usd=archive_nav,
    )


def session(tables: _Tables, signal: str) -> Session:
    _require(signal in DATES, signal, "недопустимый сигнал")
    if signal in tables.errors:
        raise tables.errors[signal]
    execution = DATES[signal]
    ledgers = {model: _Ledger() for model in MODELS}
    accounts = _rows(tables, "accounts.csv", signal)
    positions = _positions(_rows(tables, "positions.csv", signal), execution, ledgers)
    pools = _orders(_rows(tables, "orders.csv", signal), execution, positions, ledgers)
    nav = {}
    zero_rows = []
    for model in MODELS:
        nav[model], control = _zero(accounts[(model,)], ledgers[model])
        zero_rows.append(control)
    for pool in pools.values():
        for model in MODELS:
            pool.qty.setdefault(model, 0)
    return Session(signal, execution, tuple(pools[key] for key in sorted(pools)), nav, tuple(zero_rows))
