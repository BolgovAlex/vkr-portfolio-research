"""Сверка начислений, погашений и доступности на подтвержденном префиксе"""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from re import fullmatch


class InputIssue(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.status = status
        self.issue = {"key": key, "reason": reason}
        super().__init__(f"{status} {key} {reason}")


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise InputIssue(key, reason, status)


def iso(value, key):
    require(isinstance(value, str), key, "INVALID_DATE")
    try:
        first = date.fromisoformat(value)
    except ValueError as error:
        raise InputIssue(key, "INVALID_DATE") from error
    require(first.isoformat() == value, key, "INVALID_DATE")
    return value


def micro(value, key):
    require(value is not None, key, "MISSING_AMOUNT", "UNKNOWN")
    require(type(value) is int and value >= 0, key, "INVALID_AMOUNT")
    return value


def rowset(path, name, label):
    rows = path.get(name)
    key = f"{label}.{name}"
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), key, "INVALID_ROWS")
    return rows


def synthetic_id(row, key):
    sid = row.get("security_id")
    require(isinstance(sid, str) and fullmatch(r"CUSIP\.ZZ[0-9]{7}", sid) is not None,
            f"{key}.security_id", "NOT_SYNTHETIC_SECURITY")
    return sid


@dataclass(frozen=True, slots=True)
class Day:
    earned: dict
    paid: dict
    open: dict
    released: dict
    cumulative_released: int

    def amounts(self):
        amounts = {name: sum(getattr(self, name).values()) for name in ("earned", "paid", "open", "released")}
        return {**amounts, "unavailable": amounts["open"] + amounts["paid"],
                "cumulative_released": self.cumulative_released}


@dataclass(frozen=True, slots=True)
class Book:
    year: str
    model: str
    through: str | None
    days: dict
    claims: dict
    signals: tuple


def _read_claims(rows, dates, label):
    by_key, earned, paid = {}, defaultdict(dict), defaultdict(dict)
    for i, row in enumerate(rows):
        path = f"{label}.claims[{i}]"
        sid = row["security_id"]
        origin = iso(row.get("origin"), f"{path}.origin")
        key = (sid, origin)
        require(key not in by_key, path, "DUPLICATE_CLAIM")
        require(origin in dates, f"{path}.origin", "ORIGIN_OUTSIDE_PREFIX")
        amount = micro(row.get("amount_micro"), f"{path}.amount_micro")
        require("pay_close" in row, f"{path}.pay_close", "PAY_CLOSE_FIELD_MISSING", "UNKNOWN")
        pay = row["pay_close"]
        if pay is not None:
            pay = iso(pay, f"{path}.pay_close")
            require(pay in dates and pay >= origin, f"{path}.pay_close", "PAY_CLOSE_OUTSIDE_CLAIM_PREFIX")
            paid[pay][key] = amount
        by_key[key] = (amount, pay)
        earned[origin][key] = amount
    return by_key, earned, paid


def inspect_book(path, label="book"):
    require(isinstance(path, dict), label, "INVALID_BOOK")
    require(path.get("synthetic") is True, f"{label}.synthetic", "SYNTHETIC_REQUIRED")
    year, model = path.get("year"), path.get("model")
    require(isinstance(year, str) and fullmatch(r"[0-9]{4}", year) and int(year) > 1,
            f"{label}.year", "INVALID_YEAR")
    require(model in ("H", "B", "M"), f"{label}.model", "INVALID_MODEL")
    # Все коды проверяются до денежных полей, включая строки нулевого объема
    lots, orders, claims = (rowset(path, k, label) for k in ("lots", "orders", "claims"))
    for name, rows in (("lots", lots), ("orders", orders), ("claims", claims)):
        for i, row in enumerate(rows):
            synthetic_id(row, f"{label}.{name}[{i}]")
    daily = rowset(path, "daily", label)
    limit = path.get("through")
    start = f"{int(year) - 1:04d}-12-31"
    if not daily:
        require(not (lots or orders or claims), label, "RECORDS_WITHOUT_CONFIRMED_TRANSITION")
        if limit is not None:
            require(iso(limit, f"{label}.through") == start, f"{label}.through", "EMPTY_PREFIX_BOUNDARY")
        return Book(year, model, limit, {}, {}, ())

    through = iso(limit, f"{label}.through")
    raw, signals = {}, []
    for i, row in enumerate(daily):
        key = f"{label}.daily[{i}]"
        stamp = iso(row.get("date"), f"{key}.date")
        require(stamp[:4] == year and stamp not in raw and (not raw or stamp > next(reversed(raw))),
                f"{key}.date", "DATES_MUST_BE_UNIQUE_AND_ASCENDING_WITHIN_YEAR")
        require("signal" in row, f"{key}.signal", "SIGNAL_FIELD_MISSING")
        signal = row["signal"]
        if signal is not None:
            sig = iso(signal, f"{key}.signal")
            require(start <= sig < stamp and (not signals or sig > signals[-1]),
                    f"{key}.signal", "SIGNALS_MUST_BE_DISTINCT_AND_BEFORE_EXECUTION")
            signals.append(sig)
        raw[stamp] = row
    require(next(reversed(raw)) == through, f"{label}.through", "THROUGH_DIFFERS_FROM_LAST_CLOSE")

    for name, rows in (("lots", lots), ("orders", orders)):
        for i, row in enumerate(rows):
            key = f"{label}.{name}[{i}].date"
            require(iso(row.get("date"), key) in raw, key, "EXECUTION_RECORD_OUTSIDE_PREFIX")

    all_claims, earned, paid = _read_claims(claims, raw, label)
    result, active, yesterday_paid, cumulative_released = {}, {}, {}, 0
    outstanding = 0
    for stamp, row in raw.items():
        key = f"{label}.daily[{stamp}]"
        new, redeemed = earned[stamp], paid[stamp]
        recognized = micro(row.get("earned_micro"), f"{key}.earned_micro")
        settled = micro(row.get("paid_micro"), f"{key}.paid_micro")
        remaining = micro(row.get("rights_micro"), f"{key}.rights_micro")
        require(recognized == sum(new.values()), f"{key}.earned_micro", "EARNINGS_DISAGREE_WITH_CLAIMS")
        require(settled == sum(redeemed.values()), f"{key}.paid_micro", "PAYMENTS_DISAGREE_WITH_CLAIMS")
        outstanding += recognized - settled
        require(remaining == outstanding, f"{key}.rights_micro", "OPEN_RIGHTS_ROLLFORWARD_MISMATCH")
        active.update(new)
        for claim_key in redeemed:
            del active[claim_key]
        cumulative_released += sum(yesterday_paid.values())
        result[stamp] = Day(new, redeemed, active.copy(), yesterday_paid, cumulative_released)
        yesterday_paid = redeemed
    return Book(year, model, through, result, all_claims, tuple(signals))


def _next_on_or_after(values, stamp):
    index = bisect_left(values, stamp)
    return values[index] if index < len(values) else None


def _calendar_days(first, last):
    return (date.fromisoformat(last) - date.fromisoformat(first)).days if last is not None else None


def claim_details(book):
    dates = tuple(book.days)
    offsets = {stamp: i for i, stamp in enumerate(dates)}
    records = {}
    for key, (amount, pay) in book.claims.items():
        sid, origin = key
        i = offsets[pay] + 1 if pay is not None else len(dates)
        available = dates[i] if i < len(dates) else None
        next_signal = _next_on_or_after(book.signals, origin)
        first_eligible = _next_on_or_after(book.signals, available) if available is not None else None
        records[key] = {
            "security_id": sid, "origin": origin, "amount_micro": amount, "pay_close": pay,
            "available_open": available, "next_signal": next_signal, "first_eligible_signal": first_eligible,
            "available_to_next_signal_micro": (None if next_signal is None else
                                               amount if available is not None and available <= next_signal else 0),
            "origin_to_next_signal_days": _calendar_days(origin, next_signal),
            "origin_to_eligible_signal_days": _calendar_days(origin, first_eligible),
            "next_to_eligible_signal_days": (_calendar_days(next_signal, first_eligible)
                                             if next_signal is not None else None),
            "pay_to_open_days": _calendar_days(pay, available),
            "open_to_eligible_signal_days": (_calendar_days(available, first_eligible)
                                             if available is not None else None),
            "origin_to_open_sessions": (offsets[available] - offsets[origin] if available is not None else None),
            "availability_status": ("OBSERVED_OPEN" if available is not None else
                                    "OPEN_RIGHT_AT_THROUGH" if pay is None else "NEXT_OPEN_UNOBSERVED"),
        }
    return records
