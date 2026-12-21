"""Общий префикс исполнения для проверочных сценариев R24"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction


DATES = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
SIGNAL_BY_EXECUTION = {execution: signal for signal, execution in DATES.items()}
EXPECTED_ORDERS = {"2020-01-02": 30, "2020-02-03": 37}
EXPECTED_POOLS = 32
DIRECTIONS = {"BUY": 1, "SELL": -1}
RATE = Fraction(3, 10_000)
RADII = ("0", "1", "10", "100", "LIMIT")
MODES = ("FULL_CAP", "FREE_CAP")
ORDERS_HEADER = (
    "model", "signal", "execution", "security_id", "held", "close_usd", "side",
    "qty", "limit_usd", "archive_fee_usd",
)
CONTROL_HEADER = (
    "execution", "security_id", "side", "model", "radius", "mode", "qty", "capacity",
    "filled", "walk_usd", "gross_usd", "fee_usd",
)
ORDER_KEY_FIELDS = CONTROL_HEADER[:4]


@dataclass(frozen=True)
class Order:
    execution: str
    security_id: str
    side: str
    model: str
    signal: str
    held: int
    close_usd: Fraction
    qty: int
    limit_usd: Fraction
    archive_fee_usd: Fraction

    @property
    def key(self):
        return (*self.pool_key, self.model)

    @property
    def pool_key(self):
        return self.execution, self.security_id, self.side


@dataclass(frozen=True)
class Control:
    execution: str
    security_id: str
    side: str
    model: str
    radius: str
    mode: str
    qty: int
    capacity: int
    filled: int
    walk_usd: Fraction
    gross_usd: Fraction
    fee_usd: Fraction

    @property
    def order_key(self):
        return self.execution, self.security_id, self.side, self.model


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _issue(reason, key=("", "", "", ""), **context):
    execution, security_id, side, model = key
    return {
        "status": "STOP",
        "source": "orders.csv",
        "signal": SIGNAL_BY_EXECUTION.get(execution, ""),
        "execution": execution,
        "security_id": security_id,
        "side": side,
        "model": model,
        "reason": reason,
        **context,
    }


def _orders_by_pool(orders):
    pools = defaultdict(list)
    for order in orders:
        pools[order.pool_key].append(order)
    return pools


def _signed_limit_gap(side, close_usd, limit_usd):
    _check(side in DIRECTIONS, "invalid_order_side")
    gap = DIRECTIONS[side] * (limit_usd - close_usd)
    _check(close_usd > 0 and limit_usd > 0 and gap >= 0, "invalid_close_or_limit")
    return gap


def _parse_order(row, key):
    execution, security_id, side, model = key
    _check(row.keys() == set(ORDERS_HEADER), "order_schema")
    signal = row["signal"]
    _check(DATES.get(signal) == execution, "order_execution_date")
    try:
        held, qty = int(row["held"]), int(row["qty"])
        close = Fraction(row["close_usd"])
        limit = Fraction(row["limit_usd"])
        archive_fee = Fraction(row["archive_fee_usd"])
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise ValueError("order_number_format") from error
    _check(held >= 0 and qty > 0, "invalid_order_quantity")
    _check(side != "SELL" or qty <= held, "oversold_position")
    _signed_limit_gap(side, close, limit)
    _check(archive_fee == qty * close * RATE, "zero_radius_archive_fee_mismatch")
    return Order(execution, security_id, side, model, signal, held, close, qty, limit, archive_fee)


def load_orders(rows: list[dict], expected_keys: set[tuple]) -> tuple[list[Order], list[dict]]:
    """Проверить заявки по закрепленному множеству ключей и описать все противоречия"""
    counts = Counter(key[0] for key in expected_keys)
    pool_count = len({key[:3] for key in expected_keys})
    if counts != EXPECTED_ORDERS or pool_count != EXPECTED_POOLS:
        return [], [_issue("reference_order_coverage", counts=dict(sorted(counts.items())), pools=pool_count)]

    seen, orders, issues = set(), {}, []
    for line, row in enumerate(rows, 2):
        key = tuple(row.get(field) or "" for field in ORDER_KEY_FIELDS)
        if key not in expected_keys:
            issues.append(_issue("unexpected_order_key", key, line=line))
            continue
        if key in seen:
            orders.pop(key, None)
            issues.append(_issue("duplicate_order_key", key, line=line))
            continue
        seen.add(key)
        try:
            orders[key] = _parse_order(row, key)
        except ValueError as error:
            issues.append(_issue(str(error), key, line=line))

    for key in sorted(expected_keys - seen):
        issues.append(_issue("missing_order_key", key))
    for pool_key, group in sorted(_orders_by_pool(orders.values()).items()):
        if len({(order.close_usd, order.limit_usd) for order in group}) != 1:
            issues.append(_issue("different_close_or_limit_in_pool", (*pool_key, "")))
    return sorted(orders.values(), key=lambda order: order.key), issues


def prefix_execution(side, qty, close_usd, limit_usd, levels):
    """Взять первые q акций из ряда пар (число акций, отклонение от C)"""
    gap = _signed_limit_gap(side, close_usd, limit_usd)
    _check(type(qty) is int and qty >= 0, "invalid_fill_request")
    left = qty
    walk = last_deviation = Fraction(0)
    for shares, deviation in levels:
        _check(type(shares) is int and shares > 0, "invalid_level_quantity")
        _check(last_deviation <= deviation <= gap, "invalid_level_order_or_limit")
        taken = min(left, shares)
        left -= taken
        walk += taken * deviation
        last_deviation = deviation
    filled = qty - left
    gross = filled * close_usd + DIRECTIONS[side] * walk
    return filled, walk, gross, gross * RATE


def controls(orders: list[Order], invalid_pool_keys=frozenset()) -> list[Control]:
    """Рассчитать два закрепленных ряда для каждого радиуса по проверенным заявкам"""
    result = []
    for pool_key, group in _orders_by_pool(orders).items():
        if pool_key in invalid_pool_keys:
            continue
        anchor = group[0]
        close, limit = anchor.close_usd, anchor.limit_usd
        gap = _signed_limit_gap(anchor.side, close, limit)
        maximum = max(order.qty for order in group)
        for radius in RADII:
            deviation = gap if radius == "LIMIT" else min(gap, close * Fraction(int(radius), 10_000))
            for mode in MODES:
                capacity = maximum if mode == "FULL_CAP" else maximum // 2
                first = capacity // 2
                levels = tuple((shares, price) for shares, price in
                               ((first, Fraction(0)), (capacity - first, deviation)) if shares)
                for order in group:
                    fill = prefix_execution(order.side, order.qty, close, limit, levels)
                    result.append(Control(*order.key, radius, mode, order.qty, capacity, *fill))
    return sorted(result, key=lambda row: (*row.order_key, row.radius, row.mode))
