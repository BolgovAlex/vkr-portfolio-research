"""Прием четырех готовых проекций R99"""

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from r99_sol4_math import Ladder

SCOPE = Path("research/hq_reviews/r99")
BASE_SHA = "92cff144d859dc3259d86781be9c00801bf24332"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
BOOKS = tuple((y, m) for y in YEARS for m in MODELS)
CASES = ("D100", "D500", "D1000", "D2500", "D5000", "FULL", "EQUAL", "BELOW", "LEFT", "BOTTOM")
ORDER_KEY = ("year", "model", "signal", "security_id")
KEYS = {"orders": ORDER_KEY, "years": ("year", "model"), "points": ("year", "case"), "frontier": ("year", "x_lo")}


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


def optional_whole(row: dict, key: str) -> int | None:
    return None if row.get(key) in ("", None, "UNKNOWN") else whole(row, key)


def iso(row: dict, key: str) -> str:
    value = need(row, key)
    try:
        normalized = date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise Issue("STOP", f"INVALID_{key.upper()}") from error
    check(normalized == value, f"INVALID_{key.upper()}")
    return value


def read(root: Path, name: str) -> dict[tuple[str, ...], dict]:
    declared = KEYS[name]
    rows = {}
    try:
        with (root / SCOPE / f"shared/{name}.csv").open(newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                key = tuple(need(row, field) for field in declared)
                valid = key[0] in YEARS and (name not in {"orders", "years"} or key[1] in MODELS)
                valid = valid and (name != "points" or key[1] in CASES)
                check(valid and key not in rows, f"INVALID_OR_DUPLICATE_KEY/{name}/{'/'.join(key)}")
                rows[key] = row
    except FileNotFoundError as error:
        raise Issue("UNKNOWN", f"MISSING_SOURCE/{name}") from error
    return rows


@dataclass(frozen=True)
class Order:
    signal: str
    execution: str
    security: str
    submitted: int
    limit: int
    ladder: Ladder | None

    @property
    def side(self) -> str:
        return "BUY" if self.submitted > 0 else "SELL"

    @classmethod
    def read(cls, row: dict):
        signal, execution = iso(row, "signal"), iso(row, "execution")
        month, year = need(row, "month"), need(row, "year")
        check(month in {str(i) for i in range(1, 13)} and execution[:7] == f"{year}-{int(month):02d}" and
              f"{int(year)-1}-12-31" <= signal < execution, "ORDER_CALENDAR_CONFLICT")
        security, submitted, limit = need(row, "security_id"), whole(row, "submitted"), whole(row, "limit_cents")
        check(submitted != 0 and limit > 0, "NONPOSITIVE_LIMIT_OR_ZERO_SUBMISSION")
        state = row.get("status")
        if state == "UNKNOWN":
            check(all(row.get(field) in ("", None, "UNKNOWN") for field in ("filled", "price_cents")),
                  "UNKNOWN_WITH_EXECUTION_FIELDS")
            return cls(signal, execution, security, submitted, limit, None)
        check(state == "RECORDED", "UNEXPECTED_EXECUTION_STATUS")
        filled, close = whole(row, "filled"), whole(row, "price_cents")
        check(filled * submitted > 0 and abs(filled) <= abs(submitted) and close > 0, "INVALID_RECORDED_EXECUTION")
        direction = 1 if filled > 0 else -1
        check(direction * (limit - close) >= 0, "RECORDED_EXECUTION_OUTSIDE_LIMIT")
        return cls(signal, execution, security, submitted, limit, Ladder(close, abs(filled), direction, limit))


@dataclass(frozen=True)
class Band:
    start: int
    end: int
    status: str
    minimum_y: int | None
    u: int


def frontier(rows: dict, year: str) -> tuple[Band, ...]:
    bands = []
    for key, row in rows.items():
        if key[0] != year:
            continue
        lo, hi, u = (whole(row, field) for field in ("x_lo", "x_hi", "u"))
        status = row.get("status")
        minimum = optional_whole(row, "y_min")
        check(0 <= lo <= hi <= u and status in {"PASS", "FAIL", "UNKNOWN"}, "INVALID_FRONTIER_ROW")
        if status == "PASS":
            if minimum is None:
                status = "UNKNOWN"
            else:
                check(0 <= minimum <= u, "FRONTIER_MINIMUM_OUTSIDE_GRID")
        else:
            check(minimum is None, "UNEXPECTED_FRONTIER_MINIMUM")
        bands.append(Band(lo, hi, status, minimum, u))
    if not bands:
        raise Issue("UNKNOWN", "MISSING_FRONTIER_YEAR")
    bands.sort(key=lambda b: b.start)
    u = bands[0].u
    endpoint = -1
    for b in bands:
        check(b.u == u and b.start == endpoint + 1, "FRONTIER_INTERVAL_CONFLICT")
        endpoint = b.end
    check(endpoint == u, "INCOMPLETE_FRONTIER_YEAR")
    return tuple(bands)


def point_status(bands: tuple[Band, ...], x: int | None, y: int | None) -> tuple[str, str]:
    if not bands or x is None or y is None:
        return "UNKNOWN", "MISSING_DEPTH_OR_FRONTIER"
    check(0 <= x <= bands[0].u and 0 <= y <= bands[0].u, "POINT_OUTSIDE_GRID")
    band = next(b for b in bands if b.start <= x <= b.end)
    if band.status == "UNKNOWN":
        return "UNKNOWN", "FRONTIER_UNKNOWN"
    if band.status == "FAIL" or (band.minimum_y is not None and y < band.minimum_y):
        return "FAIL", "OUTSIDE_JOINT_FRONTIER"
    return "PASS", ""
