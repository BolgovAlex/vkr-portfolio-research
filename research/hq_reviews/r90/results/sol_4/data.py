"""Прием только закрепленных проекций R70 и R90"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path

BASE = Path("research/hq_reviews")
SOURCE_SHA = "7a2a2e0c25919eb5c8f829b69de497cb01bde48e"
ACCOUNTS = BASE / "r90/shared/accounts.csv"
POSITIONS = BASE / "r90/shared/positions.csv"
OUTSIDE = BASE / "r90/shared/outside.csv"
DAILY = BASE / "r70/archive/daily.csv"
EXECUTIONS = BASE / "r70/results/sol_4/output/execution.csv"
MANIFEST = BASE / "r90/sol_4.sha256"
MODELS = ("H", "B", "M")
KEY = ("year", "period", "signal", "start", "end")
ZERO = Fraction(0)


def read_csv(root: Path, path: Path) -> list[dict[str, str]]:
    with (root / path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def optional(value: str) -> Fraction | None:
    return Fraction(value) if value else None


def _check_price(value: Fraction | None):
    if value is not None and value <= 0:
        raise ValueError("Цена должна быть положительной")


@dataclass(frozen=True, order=True)
class Key:
    year: str
    period: int
    signal: str
    start: str
    end: str

    @classmethod
    def from_row(cls, row: dict[str, str]):
        key = cls(row["year"], int(row["period"]), row["signal"], row["start"], row["end"])
        if not date.fromisoformat(key.signal) < date.fromisoformat(key.start) < date.fromisoformat(key.end):
            raise ValueError(f"Некорректный период: {key}")
        if key.start[:4] != key.year or key.end[:4] != key.year:
            raise ValueError(f"Выход из года старта: {key}")
        return key

    def fields(self) -> dict:
        return dict(zip(KEY, (self.year, self.period, self.signal, self.start, self.end), strict=True))


@dataclass(frozen=True)
class Position:
    security: str
    quantities: tuple[int, ...]
    entry: Fraction | None
    exit: Fraction | None
    path_status: str
    problem: str

    def quantity(self, model: str) -> int:
        return self.quantities[MODELS.index(model)]


@dataclass(frozen=True)
class Account:
    model: str
    nav_start: Fraction
    nav_end: Fraction
    exit_fee: Fraction
    count: int
    transitions: int


@dataclass(frozen=True)
class Period:
    key: Key
    positions: dict[str, Position]
    outside: dict[str, Position]
    accounts: dict[str, Account]

    def holdings(self, model: str) -> dict[str, int]:
        return {s: lot.quantity(model) for s, lot in (self.positions | self.outside).items() if lot.quantity(model)}


@dataclass(frozen=True)
class Daily:
    nav: Fraction
    mark: Fraction
    count: int


@dataclass(frozen=True)
class Trade:
    signal: str
    date: str
    security: str
    ordinal: int
    side: str
    sent: int | None
    filled: int | None
    price: Fraction | None
    nominal: Fraction | None
    fee: Fraction | None
    outcome: str
    fill_record: str
    reference_status: str
    nonexecution_reason: str
    market_outcome: str

    @property
    def present(self) -> bool:
        return self.outcome == "FILLED" and self.fill_record == "PRESENT"


@dataclass(frozen=True)
class Inputs:
    periods: dict[tuple[str, int], Period]
    daily: dict[tuple[str, str, str], Daily]
    tape: dict[tuple[str, str, str], tuple[Trade, ...]]


def _index(rows, key_fn):
    result = {}
    for row in rows:
        key = key_fn(row)
        if key in result:
            raise ValueError(f"Повтор ключа: {key}")
        result[key] = row
    return result


def _position(row, *, outside=False):
    quantities = tuple(int(row["q_" + model]) for model in MODELS)
    if min(quantities) < 0:
        raise ValueError("Отрицательное количество в регистре R90")
    if outside:
        return Position(row["security_id"], quantities, None, None, "UNKNOWN", "OUTSIDE_START_PANEL")
    entry, exit_ = (optional(row[name]) for name in ("entry_cents", "exit_cents"))
    _check_price(entry)
    _check_price(exit_)
    status = row["status"]
    if status not in {"CONDITIONAL", "UNKNOWN", "STOP"}:
        raise ValueError(f"Непривычный статус R80: {status}")
    return Position(
        row["security_id"], quantities,
        entry / 100 if entry is not None else None, exit_ / 100 if exit_ is not None else None,
        status, row["first_problem"],
    )


def _account(row):
    model = row["model"]
    nav_start, nav_end, fee = (Fraction(row[name]) for name in ("nav_start_usd", "nav_end_usd", "exit_fee_usd"))
    count, transitions = int(row["positions"]), int(row["transitions"])
    if model not in MODELS or nav_start <= 0 or nav_end <= 0 or fee < 0 or count < 0 or transitions <= 0:
        raise ValueError("Некорректная запись счета R90")
    return Account(model, nav_start, nav_end, fee, count, transitions)


def _daily(row):
    nav, mark = Fraction(row["nav_usd"]), Fraction(row["marked_positions_usd"])
    cash = sum((Fraction(row[name]) for name in (
        "settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd",
    )), ZERO)
    count = int(row["position_count"])
    if nav != cash + mark or count < 0 or mark < 0:
        raise ValueError(f"Нарушена сверка NAV R70: {row['year']}, {row['model']}, {row['date']}")
    return Daily(nav, mark, count)


def _trade(row):
    sent = int(row["sent"]) if row["sent"] else None
    filled = int(row["filled"]) if row["filled"] else None
    price, nominal, fee = (optional(row[name]) for name in ("model_price_usd", "nominal_usd", "fee_usd"))
    trade = Trade(row["signal"], row["execution"], row["security_id"], int(row["ordinal"]), row["side"],
                  sent, filled, price, nominal, fee, row["outcome"], row["fill_record"],
                  row["reference_status"], row["nonexecution_reason"], row["market_outcome"])
    if (trade.outcome == "FILLED") != (trade.fill_record == "PRESENT") or trade.side not in {"BUY", "SELL"}:
        raise ValueError(f"Несовместимый статус или сторона записи R70: {trade}")
    if trade.present:
        _check_price(price)
        if filled is not None and (filled == 0 or (trade.side == "BUY") != (filled > 0)):
            raise ValueError(f"Неверный знак исполненного количества: {trade}")
        if nominal is not None and nominal <= 0 or fee is not None and fee < 0:
            raise ValueError(f"Неверный номинал или комиссия: {trade}")
        if price is not None and filled is not None and nominal is not None and abs(filled) * price != nominal:
            raise ValueError(f"Цена, количество и абсолютный номинал расходятся: {trade}")
    return trade


def load(root: Path) -> Inputs:
    acct_rows = _index(read_csv(root, ACCOUNTS), lambda row: (Key.from_row(row), row["model"]))
    pos_rows = _index(read_csv(root, POSITIONS), lambda row: (Key.from_row(row), row["security_id"]))
    out_rows = _index(read_csv(root, OUTSIDE), lambda row: (Key.from_row(row), row["security_id"]))
    acc = defaultdict(dict)
    for (key, model), row in acct_rows.items():
        acc[key][model] = _account(row)
    pos, outside = defaultdict(dict), defaultdict(dict)
    for (key, security), row in pos_rows.items():
        pos[key][security] = (int(row["ordinal"]), _position(row))
    for (key, security), row in out_rows.items():
        outside[key][security] = _position(row, outside=True)
    if acc.keys() != pos.keys() or not outside.keys() <= acc.keys():
        raise ValueError("Ключи счетов, состава и остатков R90 расходятся")
    periods = {}
    for key in sorted(acc):
        if set(acc[key]) != set(MODELS) or sorted(o for o, _ in pos[key].values()) != list(range(1, 17)):
            raise ValueError(f"Неполный счет или состав из 16 выпусков: {key}")
        if pos[key].keys() & outside[key].keys():
            raise ValueError(f"Один выпуск внутри и вне состава: {key}")
        if (key.year, key.period) in periods:
            raise ValueError(f"Несовместимые даты периода: {key}")
        periods[key.year, key.period] = Period(key, {s: p for s, (_, p) in pos[key].items()}, outside[key], acc[key])
    expected = {(year, k) for year in ("2019", "2020", "2021") for k in range(1, 12)}
    if periods.keys() != expected:
        raise ValueError("Сетка должна содержать 11 периодов каждого из трех годов")
    for (year, number), period in periods.items():
        following = periods.get((year, number + 1))
        if following is not None and (
            period.key.end != following.key.start or period.key.signal >= following.key.signal
            or any(period.accounts[m].nav_end != following.accounts[m].nav_start for m in MODELS)
        ):
            raise ValueError(f"Не совпала соседняя граница периодов: {period.key}")

    daily_rows = _index(read_csv(root, DAILY), lambda row: (row["year"], row["model"], row["date"]))
    trade_rows = _index(read_csv(root, EXECUTIONS),
                        lambda row: (row["year"], row["model"], row["execution"], int(row["ordinal"])))
    batches = defaultdict(list)
    for key, row in sorted(trade_rows.items()):
        batches[key[:3]].append(_trade(row))
    return Inputs(periods, {key: _daily(row) for key, row in daily_rows.items()},
                  {key: tuple(rows) for key, rows in batches.items()})
