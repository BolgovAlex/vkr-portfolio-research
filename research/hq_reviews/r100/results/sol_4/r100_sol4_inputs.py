"""Прием только подготовленных месячных оценок и проверки декабря"""

import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path

from r100_sol4_math import FEES, SLIPPAGE

SCOPE = Path("research/hq_reviews/r100")
BASE_SHA = "93a6f6c1580c28f9d4975d51d68599bed40b473f"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
BOOKS = tuple((y, m) for y in YEARS for m in MODELS)
MONTHS = tuple(range(1, 13))
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))


class Issue(ValueError):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def check(condition: bool, reason: str) -> None:
    if not condition:
        raise Issue("STOP", reason)


def amount(row: dict, key: str) -> Fraction | None:
    raw = row.get(key)
    if raw in ("", None, "UNKNOWN"):
        return None
    try:
        return Fraction(raw)
    except (ValueError, ZeroDivisionError) as error:
        raise Issue("STOP", f"INVALID_{key.upper()}") from error


def integer(row: dict, field: str, allow_missing: bool = False) -> int | None:
    value = amount(row, field)
    if value is None:
        if allow_missing:
            return None
        raise Issue("UNKNOWN", f"MISSING_{field.upper()}")
    check(value.denominator == 1, f"NONINTEGER_{field.upper()}")
    return int(value)


def iso(value: str | None, field: str) -> str:
    if value in ("", None, "UNKNOWN"):
        raise Issue("UNKNOWN", f"MISSING_{field.upper()}")
    assert value is not None
    try:
        same = date.fromisoformat(value).isoformat() == value
    except ValueError as error:
        raise Issue("STOP", f"INVALID_{field.upper()}") from error
    check(same, f"INVALID_{field.upper()}")
    return value


@dataclass(frozen=True)
class Month:
    date: str
    previous_date: str | None
    nav: Fraction | None
    cash: Fraction | None
    sales: Fraction | None
    rights: Fraction | None
    stocks: Fraction | None
    previous_nav: Fraction | None
    submitted: int | None
    recorded: int | None

    @classmethod
    def read(cls, row: dict, year: str, month: int):
        at = iso(row.get("date"), "date")
        before = None if row.get("prev_date") in ("", None, "UNKNOWN") else iso(row.get("prev_date"), "prev_date")
        prev_month = f"{int(year)-1}-12" if month == 1 else f"{year}-{month-1:02d}"
        check(at[:7] == f"{year}-{month:02d}" and (before is None or before[:7] == prev_month), "MONTH_DATE_CONFLICT")
        nav, cash, sales, rights, stocks, old = (amount(row, field) for field in
            ("nav_micro", "cash_micro", "sales_micro", "rights_micro", "stocks_micro", "prev_nav_micro"))
        if stocks is not None:
            check(stocks >= 0, "NEGATIVE_STOCKS")
        components = cash, sales, rights, stocks
        if nav is not None and all(x is not None for x in components):
            check(nav == sum(x for x in components if x is not None), "NAV_COMPONENTS_CONFLICT")
        submitted = integer(row, "submitted", allow_missing=True)
        recorded = integer(row, "recorded", allow_missing=True)
        if submitted is not None and recorded is not None:
            check(0 <= recorded <= submitted, "SUBMISSION_COUNT_CONFLICT")
        return cls(at, before, nav, cash, sales, rights, stocks, old, submitted, recorded)


def read(root: Path, table: str) -> dict[tuple, dict]:
    result = {}
    try:
        with (root / SCOPE / f"shared/{table}.csv").open(newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                year, model = row.get("year"), row.get("model")
                check((year, model) in BOOKS, f"INVALID_BOOK/{table}")
                if table == "months":
                    month = integer(row, "month")
                    check(month in MONTHS, "INVALID_MONTH")
                    key = year, model, month
                else:
                    b, f = integer(row, "b"), integer(row, "f")
                    check(b in SLIPPAGE and f in FEES, "UNKNOWN_CONTROL_RATE")
                    key = year, model, b, f
                check(key not in result, f"DUPLICATE_KEY/{table}/{key}")
                result[key] = row
    except FileNotFoundError as error:
        raise Issue("UNKNOWN", f"MISSING_SOURCE/{table}") from error
    return result
