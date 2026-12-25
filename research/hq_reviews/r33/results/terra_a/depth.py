"""Условная граница глубины для сохраненных заявок без биржевого стакана"""

import csv
import hashlib
import io
from datetime import date
from fractions import Fraction


ORDERS = "research/hq_reviews/r25/pilot/nominal/full/orders.csv"
FILLS = "research/hq_reviews/r25/pilot/nominal/full/fills.csv"
PINS = {
    ORDERS: "dbf96b73b58e0f718c20748c8437eec77664aa2057845d32fdc868dcd489af50",
    FILLS: "0eb2b72c9f9d72b345ce0403dbc4ec26dc58afacee5b8ac12013583ea4070fb3",
}
TRADE = ("model", "signal", "execution", "security_id")
ORDER_FIELDS = (*TRADE, "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
FILL_FIELDS = (*TRADE, "archived_fill", "fill_price_usd", "commission_usd")
FIELDS = (*TRADE, "side", "quantity", "first_price_usd", "limit_price_usd", "gap_usd", "price_limit_relation", "same_price_full_depth_requirement",
          "required_first_shares", "required_first_fraction", "worst_bps", "previous_first_shares",
          "previous_worst_bps", "total_depth_assumption", "source_fill_status", "observed_first_depth",
          "observed_total_depth", "actual_execution", "actual_slippage", "scope", "authorization")
CASE_FIELDS = ("case", "side", "quantity", "first_price_usd", "limit_price_usd", "price_limit_relation", "same_price_full_depth_requirement", "first_depth", "total_depth",
               "required_first_shares", "worst_bps", "previous_worst_bps", "full_coverage_status",
               "modeled_covered_shares", "modeled_uncovered_shares", "partial_worst_average_usd",
               "partial_worst_bps", "full_worst_average_usd", "full_threshold_status", "scope", "authorization")
FIRST = date(2019, 12, 31)
LAST = date(2020, 12, 30)
TARGET_BPS = Fraction(10)


class Stop(ValueError):
    """Остановка с известным ключом и действием"""

    def __init__(self, reason, *, key=None, action="depth"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _require(condition, reason, *, key=None, action="depth"):
    if not condition:
        raise Stop(reason, key=key, action=action)


def _number(value, label, *, positive=False):
    if isinstance(value, (bool, float)) or value is None or value == "":
        raise Stop(label + ": missing or inexact number", action="verify_number")
    if isinstance(value, str) and value != value.strip():
        raise Stop(label + ": padded number", action="verify_number")
    try:
        result = Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop(label + ": invalid exact number", action="verify_number") from error
    if positive and result <= 0:
        raise Stop(label + ": nonpositive number", action="verify_number")
    return result


def _integer(value, label, *, nonnegative=False, positive=False):
    result = _number(value, label)
    _require(result.denominator == 1, label + ": non-integer quantity", action="verify_number")
    number = result.numerator
    _require((not nonnegative or number >= 0) and (not positive or number > 0),
             label + ": invalid quantity", action="verify_number")
    return number


def _day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or not FIRST <= parsed <= LAST:
            raise ValueError("noncanonical or outside development")
        return parsed
    except (TypeError, ValueError) as error:
        raise Stop("invalid or out-of-period date", action="verify_date") from error


def _market(side, quantity, first_price, limit_price):
    _require(side in ("BUY", "SELL"), "unsupported side", action="verify_side")
    quantity = _integer(quantity, "quantity", positive=True)
    first = _number(first_price, "first price", positive=True)
    limit = _number(limit_price, "limit price", positive=True)
    gap = limit - first if side == "BUY" else first - limit
    _require(gap >= 0, "first price violates limit", action="verify_limit")
    return quantity, first, limit, gap


def _bps(quantity, first, gap, first_shares):
    return Fraction(10000 * (quantity - first_shares)) * gap / (quantity * first)


def minimum(side, quantity, first_price, limit_price):
    """Минимум гарантированного первого блока при полной глубине до лимита

    При совпадении первой цены с лимитом формульный минимум блока равен нулю,
    но условная полная глубина Q до лимита тогда должна находиться по той же цене
    """
    quantity, first, limit, gap = _market(side, quantity, first_price, limit_price)
    allowance = Fraction(quantity) if gap == 0 else quantity * first / (1000 * gap)
    allowed_away = allowance.numerator // allowance.denominator
    required = max(0, quantity - allowed_away)
    _require(0 <= required <= quantity, "required depth outside order", action="verify_boundary")
    worst = _bps(quantity, first, gap, required)
    previous = None if required == 0 else _bps(quantity, first, gap, required - 1)
    _require(worst <= TARGET_BPS and (previous is None or previous > TARGET_BPS),
             "depth boundary is not minimal", action="verify_boundary")
    return {"side": side, "quantity": quantity, "first_price_usd": first, "limit_price_usd": limit,
            "gap_usd": gap, "price_limit_relation": "EQUAL" if gap == 0 else "DISTINCT",
            "same_price_full_depth_requirement": quantity if gap == 0 else None,
            "required_first_shares": required, "required_first_fraction": Fraction(required, quantity),
            "worst_bps": worst, "previous_first_shares": None if required == 0 else required - 1,
            "previous_worst_bps": previous}


def coverage(side, quantity, first_price, limit_price, first_depth, total_depth):
    """Условный результат известной глубины с отдельной оценкой исполненной части"""
    quantity, first, limit, gap = _market(side, quantity, first_price, limit_price)
    first_depth = None if first_depth is None else _integer(first_depth, "first depth", nonnegative=True)
    total_depth = None if total_depth is None else _integer(total_depth, "total depth", nonnegative=True)
    _require(first_depth is None or first_depth <= quantity, "first depth exceeds order", action="verify_depth")
    _require(first_depth is None or total_depth is None or first_depth <= total_depth,
             "first depth exceeds total depth", action="verify_depth")
    # Полное количество на первой цене само достаточно даже при неизвестной общей глубине
    covered = quantity if total_depth is None and first_depth == quantity else None if total_depth is None else min(quantity, total_depth)
    unfilled = None if covered is None else quantity - covered
    status = "UNKNOWN" if covered is None else "CONDITIONAL_SUFFICIENT" if covered == quantity else "NOT_PROVEN"
    part_average = part_bps = full_average = None
    threshold = "UNKNOWN"
    if covered is not None and covered > 0:
        if first_depth is not None:
            _require(first_depth <= covered, "first depth exceeds covered part", action="verify_depth")
            part_average = (first_depth * first + (covered - first_depth) * limit) / covered
            part_bps = _bps(covered, first, gap, first_depth)
        elif gap == 0:
            # Все акции до совпадающего лимита имеют одну цену, даже если первый блок неизвестен
            part_average, part_bps = first, Fraction(0)
        if covered == quantity and part_average is not None:
            full_average = part_average
            threshold = "WITHIN_10_BPS" if part_bps <= TARGET_BPS else "ABOVE_10_BPS"
    return {"full_coverage_status": status, "modeled_covered_shares": covered, "modeled_uncovered_shares": unfilled,
            "partial_worst_average_usd": part_average, "partial_worst_bps": part_bps,
            "full_worst_average_usd": full_average, "full_threshold_status": threshold,
            "first_depth_status": "UNKNOWN" if first_depth is None else "CONDITIONAL",
            "total_depth_status": "UNKNOWN" if total_depth is None else "CONDITIONAL",
            "observed_depth": "UNKNOWN", "actual_execution": "UNKNOWN", "actual_slippage": "UNKNOWN",
            "scope": "TEST_ONLY", "authorization": "NOT_GRANTED"}


def _csv(raw, fields, label):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        _require(tuple(reader.fieldnames or ()) == fields, label + ": invalid header", action="verify_source")
        rows = list(reader)
        _require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                 label + ": malformed row", action="verify_source")
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Stop(label + ": malformed CSV", action="verify_source") from error


def _read(read, path, fields):
    try:
        raw = read(path)
    except OSError as error:
        raise Stop("input unavailable", key={"path": path}, action="verify_source") from error
    _require(isinstance(raw, bytes) and hashlib.sha256(raw).hexdigest() == PINS[path],
             "input SHA mismatch", key={"path": path}, action="verify_source")
    try:
        return _csv(raw, fields, path)
    except Stop as error:
        if not error.key:
            raise Stop(error.reason, key={"path": path}, action=error.action) from error
        raise


def _index(rows, fields, label):
    result = {}
    for row in rows:
        try:
            key = tuple(row[name] for name in fields)
        except KeyError as error:
            raise Stop(label + ": missing key field", action="verify_source") from error
        _require(all(isinstance(value, str) and value and value == value.strip() for value in key),
                 label + ": invalid key", action="verify_source")
        _require(key not in result, label + ": duplicate key", key=dict(zip(fields, key)), action="verify_source")
        result[key] = row
    return result


def _record(order, fill):
    key = {name: order.get(name, "") for name in TRADE}
    _require(all(isinstance(value, str) and value and value == value.strip() for value in key.values()) and
             key["model"] in ("H", "B", "M"), "invalid order key", key=key, action="verify_order")
    _require(all(fill.get(name) == value for name, value in key.items()), "order and fill keys differ",
             key=key, action="verify_fill")
    try:
        _require(_day(key["signal"]) < _day(key["execution"]), "execution not after signal", key=key, action="verify_order")
        held = _integer(order.get("held_at_signal"), "held", nonnegative=True)
        signed = _integer(order.get("signed_order"), "signed")
        _require(signed != 0 and (signed > 0 or -signed <= held), "invalid signed order", key=key, action="verify_order")
        _number(order.get("signal_mark_usd"), "signal mark", positive=True)
        archived_fill = _integer(fill.get("archived_fill"), "archived fill")
        _require(archived_fill == signed, "saved fill is not full conditional order", key=key, action="verify_fill")
        result = minimum("BUY" if signed > 0 else "SELL", abs(signed), fill.get("fill_price_usd"), order.get("order_limit_usd"))
    except Stop as error:
        if not error.key:
            raise Stop(error.reason, key=key, action=error.action) from error
        raise
    result.update(key, total_depth_assumption="AT_LEAST_Q_TO_LIMIT", source_fill_status="SAVED_CONDITIONAL_FULL",
                  observed_first_depth="UNKNOWN", observed_total_depth="UNKNOWN", actual_execution="UNKNOWN",
                  actual_slippage="UNKNOWN", scope="TEST_ONLY", authorization="NOT_GRANTED")
    return {name: "" if result.get(name) is None else result[name] for name in FIELDS}


def build(read):
    """Пересчитать 64 отдельные сохраненные заявки с проверкой фиксаций"""
    orders = _index(_read(read, ORDERS, ORDER_FIELDS), TRADE, "orders")
    fills = _index(_read(read, FILLS, FILL_FIELDS), TRADE, "fills")
    _require(len(orders) == 64 and len(fills) == 64 and set(orders) == set(fills),
             "saved order and fill coverage differs", action="verify_source")
    return [_record(orders[key], fills[key]) for key in sorted(orders)]


def examples():
    """Изолированные случаи порога и недостаточной глубины"""
    cases = (
        ("equality_threshold", "BUY", 10, "100", "101", 9, 10),
        ("one_share", "SELL", 1, "100", "95", 1, 1),
        ("price_at_limit", "BUY", 10, "100", "100", 0, 10),
        ("equal_price_unknown_first_full", "BUY", 10, "100", "100", None, 10),
        ("equal_price_unknown_first_partial", "SELL", 10, "100", "100", None, 4),
        ("unknown_depth", "BUY", 10, "100", "101", None, None),
        ("known_first_full_total_unknown", "BUY", 10, "100", "101", 10, None),
        ("insufficient_depth", "SELL", 10, "100", "95", 4, 4),
        ("no_depth", "BUY", 10, "100", "101", 0, 0),
        ("partial_beyond_first", "SELL", 10, "100", "95", 2, 4),
        ("sufficient_but_exceeds", "BUY", 10, "100", "101", 8, 10),
    )
    result = []
    for name, side, quantity, first, limit, first_depth, total_depth in cases:
        bound = minimum(side, quantity, first, limit)
        covered = coverage(side, quantity, first, limit, first_depth, total_depth)
        row = dict(case=name, first_depth="UNKNOWN" if first_depth is None else first_depth,
                   total_depth="UNKNOWN" if total_depth is None else total_depth, **bound, **covered)
        result.append({field: "UNKNOWN" if row.get(field) is None and field not in ("previous_worst_bps", "same_price_full_depth_requirement") else
                       "" if row.get(field) is None else row[field] for field in CASE_FIELDS})
    return result
