"""Отчет по сохраненным условным заявкам США"""

from fractions import Fraction
from types import MappingProxyType
from typing import Any


# Первые сессии из календаря R71, полную опись проверяет run.py
FIRST_SESSIONS = MappingProxyType({
    "2019-12-31": "2020-01-02",
    "2020-01-31": "2020-02-03",
    "2020-02-28": "2020-03-02",
    "2020-03-31": "2020-04-01",
    "2020-04-30": "2020-05-01",
    "2020-05-29": "2020-06-01",
    "2020-06-30": "2020-07-01",
    "2020-07-31": "2020-08-03",
    "2020-08-31": "2020-09-01",
    "2020-09-30": "2020-10-01",
    "2020-10-30": "2020-11-02",
    "2020-11-30": "2020-12-01",
})

CENT_MICRO = 10_000
START_MICRO = 100_000 * 1_000_000
BP = 10_000
FEE_BP = 3
TOTALS = ("submitted", "fills", "rejected", "gross_micro", "fee_micro", "base_micro", "drift_micro",
          "rejected_signal_micro")


class InputIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def required(record, field, key):
    value = record.get(field)
    if value is None:
        raise InputIssue("UNKNOWN", key, f"MISSING_{field.upper()}")
    return value


def integer(record, field, key, *, minimum=None):
    value = required(record, field, key)
    if type(value) is not int or (minimum is not None and value < minimum):
        raise InputIssue("STOP", key, f"INVALID_{field.upper()}")
    return value


def row_key(row, index):
    entry = f"rows/{index}"
    if not isinstance(row, dict):
        raise InputIssue("STOP", entry, "EXPECTED_ROW_OBJECT")
    signal = required(row, "signal", entry)
    day = required(row, "date", entry)
    issue = required(row, "security_id", entry)
    if not isinstance(issue, str) or not issue or issue != issue.strip():
        raise InputIssue("STOP", entry, "INVALID_SECURITY_ID")
    if not isinstance(signal, str) or not isinstance(day, str) or FIRST_SESSIONS.get(signal) != day:
        raise InputIssue("STOP", entry, "NOT_FIRST_SESSION_OF_SIGNAL")
    return signal, issue


def check_order(row, key):
    change = integer(row, "change", key)
    if change == 0:
        raise InputIssue("STOP", key, "ZERO_ORDER_CHANGE")
    filled = integer(row, "filled", key)
    if filled not in (0, change):
        raise InputIssue("STOP", key, "NOT_FULL_SIZE_IN_ORDER_DIRECTION")
    mark = integer(row, "mark_cents", key, minimum=1)
    price = integer(row, "price_cents", key, minimum=1)
    limit = integer(row, "limit_cents", key, minimum=1)
    passes = price <= limit if change > 0 else price >= limit
    if bool(filled) != passes:
        raise InputIssue("STOP", key, "FILL_CONTRADICTS_LIMIT_TEST")
    fee = integer(row, "fee_micro", key, minimum=0)
    if fee != FEE_BP * abs(filled) * price:
        raise InputIssue("STOP", key, "FEE_CONTRADICTS_3_BP")
    return change, filled, mark, price, fee


def ratios(totals):
    base, drift, fee = (totals[field] for field in ("base_micro", "drift_micro", "fee_micro"))
    return {
        **totals,
        "drift_bp": str(Fraction(BP * drift, base)) if base else None,
        "cost_bp": str(Fraction(BP * (drift + fee), START_MICRO)),
    }


def execution_cost(request):
    model = required(request, "model", "model")
    if model not in ("H", "B", "M"):
        raise InputIssue("STOP", "model", "INVALID_MODEL")
    regime = required(request, "regime", "regime")
    if regime not in ("0", "1", "2"):
        raise InputIssue("STOP", "regime", "INVALID_REGIME")
    complete = required(request, "complete", "complete")
    if type(complete) is not bool:
        raise InputIssue("STOP", "complete", "EXPECTED_COMPLETE_FLAG")
    if not complete:
        raise InputIssue("UNKNOWN", "complete", "ORDER_LOG_NOT_ATTESTED_COMPLETE")
    rows = required(request, "rows", "rows")
    if not isinstance(rows, list):
        raise InputIssue("STOP", "rows", "EXPECTED_ORDER_ROW_LIST")

    by_side = {side: dict.fromkeys(TOTALS, 0) for side in ("buy", "sell")}
    seen = set()
    for index, row in enumerate(rows):
        order_key = row_key(row, index)
        key = "/".join(order_key)
        if order_key in seen:
            raise InputIssue("STOP", key, "DUPLICATE_SIGNAL_SECURITY")
        seen.add(order_key)
        change, filled, mark, price, fee = check_order(row, key)
        totals = by_side["buy" if change > 0 else "sell"]
        totals["submitted"] += 1
        if filled:
            lots = abs(filled)
            totals["fills"] += 1
            totals["gross_micro"] += CENT_MICRO * lots * price
            totals["fee_micro"] += fee
            totals["base_micro"] += CENT_MICRO * lots * mark
            totals["drift_micro"] += CENT_MICRO * filled * (price - mark)
        else:
            totals["rejected"] += 1
            totals["rejected_signal_micro"] += CENT_MICRO * abs(change) * mark

    totals = {field: sum(side[field] for side in by_side.values()) for field in TOTALS}
    return {"status": "OK", **ratios(totals),
            "by_side": {name: ratios(side) for name, side in by_side.items()}}


def process(request: object) -> dict[str, Any]:
    """Проверяет журнал и суммирует только прошедшие лимит записи"""
    if not isinstance(request, dict) or request.get("op") != "execution_cost":
        return {"status": "STOP", "key": "op", "reason": "EXPECTED_EXECUTION_COST_REQUEST"}
    try:
        return execution_cost(request)
    except InputIssue as error:
        return {"status": error.status, "key": error.key, "reason": str(error)}
