"""Прием пяти подготовленных таблиц R98, без повторного извлечения данных"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path

from r98_sol4_math import CENT_MICRO, CONTROL_BP, FEE_BP, Limit, price_limit

SCOPE = Path("research/hq_reviews/r98")
SOURCE_SHA = "ee24c14effe6d0ffd8aee71499e158b8cfa88184"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
BOOKS = tuple((y, m) for y in YEARS for m in MODELS)
MONTHS = tuple(str(i) for i in range(1, 13))
ORDER_KEY = ("year", "model", "signal", "security_id")


class Issue(ValueError):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def check(condition: bool, reason: str) -> None:
    if not condition:
        raise Issue("STOP", reason)


def need(row: dict, key: str) -> str:
    value = row.get(key)
    if value in ("", None, "UNKNOWN"):
        raise Issue("UNKNOWN", f"MISSING_{key.upper()}")
    return value


def whole(row: dict, key: str) -> int:
    value = need(row, key)
    try:
        return int(value)
    except ValueError as error:
        raise Issue("STOP", f"INVALID_{key.upper()}") from error


def iso(row: dict, key: str) -> str:
    value = need(row, key)
    try:
        check(date.fromisoformat(value).isoformat() == value, f"INVALID_{key.upper()}")
    except ValueError as error:
        raise Issue("STOP", f"INVALID_{key.upper()}") from error
    return value


def lookup(records: dict, key: tuple[str, ...]) -> dict:
    if key not in records:
        raise Issue("UNKNOWN", f"MISSING_ROW/{'/'.join(key)}")
    return records[key]


def read(root: Path, name: str, keys: tuple[str, ...]) -> dict[tuple[str, ...], dict]:
    result = {}
    try:
        with (root / SCOPE / f"shared/{name}.csv").open(newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                key = tuple(need(row, field) for field in keys)
                check(key[:2] in BOOKS and key not in result, f"INVALID_OR_DUPLICATE_KEY/{name}/{'/'.join(key)}")
                result[key] = row
    except FileNotFoundError as error:
        raise Issue("UNKNOWN", f"MISSING_SOURCE/{name}") from error
    return result


@dataclass(frozen=True)
class Execution:
    close: int
    quantity: int
    guard: Limit


@dataclass(frozen=True)
class Order:
    signal: str
    date: str
    month: str
    security: str
    submitted: int
    limit: int
    execution: Execution | None

    @property
    def side(self) -> str:
        return "BUY" if self.submitted > 0 else "SELL"

    @classmethod
    def read(cls, row: dict):
        signal, day = iso(row, "signal"), iso(row, "execution")
        month, year = need(row, "month"), need(row, "year")
        check(month in MONTHS and day.startswith(f"{year}-{int(month):02d}-") and signal < day, "ORDER_CALENDAR_CONFLICT")
        security, submitted, limit = need(row, "security_id"), whole(row, "submitted"), whole(row, "limit_cents")
        check(submitted != 0 and limit > 0, "NONPOSITIVE_LIMIT_OR_ZERO_SUBMISSION")
        state = row.get("status")
        if state == "UNKNOWN":
            check(all(row.get(field) in ("", None, "UNKNOWN") for field in ("filled", "price_cents")),
                  "UNKNOWN_WITH_EXECUTION_FIELDS")
            return cls(signal, day, month, security, submitted, limit, None)
        check(state == "RECORDED", "UNEXPECTED_EXECUTION_STATUS")
        filled, close = whole(row, "filled"), whole(row, "price_cents")
        check(filled * submitted > 0 and abs(filled) <= abs(submitted) and close > 0, "INVALID_RECORDED_EXECUTION")
        guard = price_limit(close, limit, filled)
        check(guard.last_bp is not None, "RECORDED_EXECUTION_OUTSIDE_LIMIT")
        return cls(signal, day, month, security, submitted, limit, Execution(close, filled, guard))


@dataclass(frozen=True)
class Packet:
    signal: str
    date: str
    end: str
    rows: tuple[Order, ...]
    cash: int
    day_cash: int
    reserve: int
    prior_status: str


@dataclass(frozen=True)
class Book:
    packets: tuple[Packet, ...]
    controls: dict[tuple[str, int], dict]
    joint_status: str
    joint_last: Fraction | None

    @property
    def orders(self) -> list[Order]:
        return [r for p in self.packets for r in p.rows]


def _audit_rows(month: str, raw: dict, rows: list[Order], signal: str, day: str) -> None:
    check(all((r.signal, r.date) == (signal, day) for r in rows), f"PACKET_DATE_CONFLICT/{month}")
    expected = whole(raw, "submitted")
    if len(rows) < expected:
        raise Issue("UNKNOWN", f"MISSING_ORDER_ROWS/{month}")
    executes = [(r, r.execution) for r in rows if r.execution is not None]
    check(len(rows) == expected and len(executes) == whole(raw, "recorded"), f"PACKET_ORDER_COUNT_CONFLICT/{month}")
    buy = sum(e.close * e.quantity for _, e in executes if e.quantity > 0)
    sell = sum(e.close * -e.quantity for _, e in executes if e.quantity < 0)
    check((CENT_MICRO * buy, CENT_MICRO * sell, FEE_BP * (buy + sell)) ==
          tuple(whole(raw, f) for f in ("buy_micro", "sell_micro", "fees_micro")), f"NOMINAL_OR_FEE_CONFLICT/{month}")
    reserve = sum(r.limit * r.submitted * (CENT_MICRO + FEE_BP) for r in rows if r.submitted > 0)
    check(reserve == whole(raw, "reserve_micro"), f"RESERVE_CONFLICT/{month}")


def _joint(domain: dict) -> tuple[str, Fraction | None]:
    status = domain.get("status")
    if status is None:
        raise Issue("UNKNOWN", "MISSING_JOINT_STATUS")
    check(status in {"BOUND", "FULL", "EMPTY", "UNKNOWN"}, "INVALID_JOINT_STATUS")
    if status in {"EMPTY", "UNKNOWN"}:
        check(domain.get("last_bp") in (None, "", "UNKNOWN"), "UNEXPECTED_JOINT_MAXIMUM")
        return status, None
    try:
        limit = Fraction(need(domain, "last_bp"))
    except (ValueError, ZeroDivisionError) as error:
        if isinstance(error, Issue):
            raise
        raise Issue("STOP", "INVALID_JOINT_MAXIMUM") from error
    check((status == "FULL" and limit == CONTROL_BP[-1]) or (status == "BOUND" and 0 <= limit < CONTROL_BP[-1]),
          "JOINT_MAXIMUM_OUTSIDE_CONTROL_DOMAIN")
    return status, limit


def book(key: tuple[str, str], orders: list[Order], years: dict, packets: dict, controls: dict, domain: dict) -> Book:
    annual = lookup(years, key)
    year = key[0]
    start, end = iso(annual, "start"), iso(annual, "end")
    check(start == f"{int(year) - 1}-12-31" and end == f"{year}-12-31", "INCORRECT_YEAR_BOUNDS")
    group = defaultdict(list)
    for order in orders:
        group[order.month].append(order)
    out, control = [], {}
    anchor = start
    for month in MONTHS:
        frame = lookup(packets, (*key, month))
        signal, date_, end_ = (iso(frame, f) for f in ("signal", "execution", "end"))
        check(anchor == signal < date_ <= end_ and end_.startswith(f"{year}-{int(month):02d}-"), f"PACKET_CALENDAR_CONFLICT/{month}")
        rows = group[month]
        _audit_rows(month, frame, rows, signal, date_)
        prior = need(frame, "prior_status") if frame.get("prior_status") != "UNKNOWN" else "UNKNOWN"
        check(prior in {"PASS", "UNKNOWN", "FAIL"}, "INVALID_PRIOR_STATUS")
        out.append(Packet(signal, date_, end_, tuple(rows), whole(frame, "cash_micro"),
                          whole(frame, "day_cash_micro"), whole(frame, "reserve_micro"), prior))
        for bp in CONTROL_BP:
            control_key = (*key, month, str(bp))
            if control_key in controls:
                control[month, bp] = controls[control_key]
        anchor = end_
    check(anchor == end and len(orders) == whole(annual, "submitted")
          and sum(r.execution is not None for r in orders) == whole(annual, "recorded"), "YEAR_TOTAL_CONFLICT")
    joint, limit = _joint(domain[key]) if key in domain else ("UNKNOWN", None)
    return Book(tuple(out), control, joint, limit)
