"""Прием выданной сетки R91 и двух архивных проекций"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path

BASE = Path("research/hq_reviews")
SOURCE_SHA = "d514967cf24541b1e4406b4f94a77ce922c656c6"
WINDOWS = BASE / "r91/shared/windows.csv"
BATCHES = BASE / "r78/shared/batches.csv"
ORDERS = BASE / "r70/results/sol_4/output/execution.csv"
MANIFEST = BASE / "r91/sol_4.sha256"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
LABELS = ("YEAR", "CORE", *(str(period) for period in range(13)))
ZERO = Fraction(0)
INITIAL = Fraction(100_000)


def read_csv(root: Path, path: Path) -> list[dict[str, str]]:
    with (root / path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _optional(value: str) -> Fraction | None:
    return Fraction(value) if value else None


@dataclass(frozen=True)
class Period:
    year: str
    model: str
    period: int
    start: str
    end: str
    transitions: int
    start_nav: Fraction
    end_nav: Fraction
    fee: Fraction
    kind: str

    @classmethod
    def from_row(cls, row):
        values = cls(row["year"], row["model"], int(row["period"]), row["start"], row["end"],
                     int(row["transitions"]), Fraction(row["start_usd"]), Fraction(row["end_usd"]),
                     Fraction(row["fee_usd"]), row["kind"])
        d = (date.fromisoformat(values.end) - date.fromisoformat(values.start)).days
        if not 1 <= values.transitions <= d or min(values.start_nav, values.end_nav) <= 0 or values.fee < 0:
            raise ValueError(f"Некорректное окно: {values.year}, {values.model}, {values.period}")
        return values


@dataclass(frozen=True)
class Reference:
    year: str
    model: str
    signal: str
    execution: str
    buy: Fraction
    sell: Fraction
    gross: Fraction
    fee: Fraction
    nav_after: Fraction
    strict_status: str

    @classmethod
    def from_row(cls, row):
        buy, sell, gross, fee, nav = (Fraction(row[name]) for name in (
            "buy_usd", "sell_usd", "gross_usd", "fees_usd", "nav_after_usd",
        ))
        obj = cls(row["year"], row["model"], row["signal"], row["execution"],
                  buy, sell, gross, fee, nav, row["strict_status"])
        if min(obj.buy, obj.sell, obj.fee) < 0 or obj.buy + obj.sell != obj.gross or obj.signal >= obj.execution:
            raise ValueError(f"Некорректная партия R78: {obj.year}, {obj.model}, {obj.execution}")
        return obj


@dataclass(frozen=True)
class Order:
    signal: str
    execution: str
    security: str
    ordinal: int
    side: str
    sent: int | None
    filled: int | None
    limit: Fraction | None
    price: Fraction | None
    nominal: Fraction | None
    fee: Fraction | None
    outcome: str
    fill_record: str
    reference_status: str
    other_book_context: str
    reason: str
    market_outcome: str

    @property
    def recorded(self) -> bool:
        return self.outcome == "FILLED" and self.fill_record == "PRESENT"

    @classmethod
    def from_row(cls, row):
        sent, filled = (int(row[name]) if row[name] else None for name in ("sent", "filled"))
        limit, price, nominal, fee = (_optional(row[name]) for name in (
            "limit_usd", "model_price_usd", "nominal_usd", "fee_usd",
        ))
        obj = cls(row["signal"], row["execution"], row["security_id"], int(row["ordinal"]), row["side"],
                  sent, filled, limit, price, nominal, fee, row["outcome"], row["fill_record"],
                  row["reference_status"], row["other_book_context"], row["nonexecution_reason"], row["market_outcome"])
        if obj.side not in {"BUY", "SELL"}:
            raise ValueError(f"Неизвестная сторона подачи: {obj.execution}, {obj.ordinal}")
        if obj.recorded:
            if filled is not None and (filled == 0 or (obj.side == "BUY") != (filled > 0)):
                raise ValueError(f"Несовместимый знак количества: {obj.execution}, {obj.ordinal}")
            if (price is not None and price <= 0) or (nominal is not None and nominal <= 0) or (
                fee is not None and fee < 0
            ):
                raise ValueError(f"Непригодная цена, номинал или комиссия: {obj.execution}, {obj.ordinal}")
            if filled is not None and price is not None and nominal is not None and abs(filled) * price != nominal:
                raise ValueError(f"Номинал расходится с ценой и количеством: {obj.execution}, {obj.ordinal}")
        return obj


@dataclass(frozen=True)
class Batch:
    period: Period
    reference: Reference
    orders: tuple[Order, ...]


@dataclass(frozen=True)
class Inputs:
    periods: dict[tuple[str, str], tuple[Period, ...]]
    batches: dict[tuple[str, str, int], Batch]


def _index(rows, key_fn):
    indexed = {}
    for row in rows:
        key = key_fn(row)
        if key in indexed:
            raise ValueError(f"Повтор ключа: {key}")
        indexed[key] = row
    return indexed


def period_at(execution: str, periods: tuple[Period, ...]) -> Period:
    matched = [period for period in periods if period.start < execution <= period.end]
    if len(matched) != 1:
        raise ValueError(f"Дата исполнения не попала ровно в один период: {execution}")
    return matched[0]


def _periods(root: Path) -> dict[tuple[str, str], tuple[Period, ...]]:
    raw = _index(read_csv(root, WINDOWS), lambda r: (r["year"], r["model"], int(r["period"])))
    expected = {(year, model, number) for year in YEARS for model in MODELS for number in range(13)}
    if raw.keys() != expected:
        raise ValueError("Неполная сетка year, model, period")
    result = {}
    for year in YEARS:
        for model in MODELS:
            sequence = tuple(Period.from_row(raw[year, model, number]) for number in range(13))
            if sequence[0].start_nav != INITIAL or sequence[12].fee != ZERO:
                raise ValueError(f"Некорректный стартовый капитал или комиссия хвоста: {year}, {model}")
            if [r.kind for r in sequence] != ["opening", *(["complete"] * 11), "closing"]:
                raise ValueError(f"Нет последовательности opening, complete, closing: {year}, {model}")
            if any(left.end != right.start or left.end_nav != right.start_nav
                   for left, right in zip(sequence, sequence[1:])):
                raise ValueError(f"Нарушена смежность дат или NAV: {year}, {model}")
            result[year, model] = sequence
        calendars = {tuple((r.start, r.end, r.transitions) for r in result[year, model]) for model in MODELS}
        if len(calendars) != 1:
            raise ValueError(f"Календари трех книг расходятся: {year}")
    return result


def load(root: Path) -> Inputs:
    periods = _periods(root)
    raw_batches = _index(read_csv(root, BATCHES), lambda r: (r["year"], r["model"], r["execution"]))
    expected = {(year, model, p.end) for (year, model), sequence in periods.items() for p in sequence[:12]}
    if raw_batches.keys() != expected:
        raise ValueError("Даты партий R78 не совпадают с 12 закрытиями основной сетки")
    refs = {key: Reference.from_row(row) for key, row in raw_batches.items()}

    tape = defaultdict(list)
    raw_orders = _index(read_csv(root, ORDERS), lambda r: (r["year"], r["model"], r["execution"], int(r["ordinal"])))
    for key, row in sorted(raw_orders.items()):
        group = key[:3]
        if group not in refs or row["signal"] != refs[group].signal:
            raise ValueError(f"Подача вне закрепленной партии R78: {key}")
        tape[group].append(Order.from_row(row))

    result = {}
    for key, ref in refs.items():
        p = period_at(ref.execution, periods[ref.year, ref.model])
        if ref.execution != p.end or ref.fee != p.fee or ref.nav_after != p.end_nav:
            raise ValueError(f"Партия, комиссия или NAV R78 не совпали с R91: {key}")
        result[ref.year, ref.model, p.period] = Batch(p, ref, tuple(tape[key]))
    return Inputs(periods, result)
