"""Контроли объема покупки на основе денег, резерва и округления лотов."""

from dataclasses import dataclass
from fractions import Fraction
from numbers import Integral


ZERO = Fraction(0)
ONE = Fraction(1)


@dataclass(frozen=True)
class _Interval:
    lower: Fraction
    upper: Fraction
    lower_inclusive: bool = True
    upper_inclusive: bool = True


UNIT_INTERVAL = _Interval(ZERO, ONE)


def _intersect(first, second):
    if first is None or second is None:
        return None
    lower, upper = max(first.lower, second.lower), min(first.upper, second.upper)
    closed_lower = all(part.lower != lower or part.lower_inclusive for part in (first, second))
    closed_upper = all(part.upper != upper or part.upper_inclusive for part in (first, second))
    if lower > upper or (lower == upper and not (closed_lower and closed_upper)):
        return None
    return _Interval(lower, upper, closed_lower, closed_upper)


def _render(interval):
    if interval is None:
        return None
    return {
        "lower": str(interval.lower),
        "upper": str(interval.upper),
        "lower_inclusive": interval.lower_inclusive,
        "upper_inclusive": interval.upper_inclusive,
    }


def _orders(orders):
    normalized = {}
    for security, lots, limit in orders:
        if security in normalized:
            raise ValueError(f"Повторная заявка по бумаге {security}")
        if isinstance(lots, bool) or not isinstance(lots, Integral) or lots == 0:
            raise ValueError("Нужен ненулевой целый объем заявки")
        price = Fraction(str(limit))
        if price <= 0:
            raise ValueError("Лимит должен быть положительным")
        normalized[security] = (int(lots), price)
    return normalized


def _fee_rate(fee_bps):
    rate = Fraction(str(fee_bps)) / 10000
    if rate < 0:
        raise ValueError("Комиссия должна быть неотрицательной")
    return rate


def _full_buy_cost(orders, fee):
    return sum((lots * limit for lots, limit in orders.values() if lots > 0), ZERO) * (1 + fee)


def _nav(value):
    nav = Fraction(str(value))
    if nav <= 0:
        raise ValueError("NAV должен быть положительным")
    return nav


def fixed_controls(cash, nav, orders, observed_excess_mark_value, fee_bps=3):
    """Посчитать заявки при резерве 20% NAV и при резерве по стоимости превышения."""
    nav = _nav(nav)
    cash, observed = Fraction(str(cash)), Fraction(str(observed_excess_mark_value))
    if observed < 0:
        raise ValueError("Стоимость наблюдаемого превышения должна быть неотрицательной")
    orders = [(security, lots, str(limit)) for security, lots, limit in orders]
    cost = _full_buy_cost(_orders(orders), _fee_rate(fee_bps))
    result = {"full_buy_cost": str(cost)}
    for label, reserve in (("fixed_20pct_nav", nav / 5), ("observed_excess", observed)):
        scale = max(ZERO, min(ONE, (cash - reserve) / cost)) if cost else ONE
        scaled = []
        for security, lots, limit in orders:
            quantity = int(lots) if lots < 0 else lots * scale // 1
            if quantity:
                scaled.append([security, quantity, limit])
        result[label] = {"reserve": str(reserve), "scale": str(scale), "orders": scaled}
    return result


def _matching_scale(original, selected):
    if selected is None:
        return None, "no_selected_action"
    original_sales = {security: order for security, order in original.items() if order[0] < 0}
    selected_sales = {security: order for security, order in selected.items() if order[0] < 0}
    if original_sales != selected_sales:
        return None, "sales_changed"
    for security, (lots, limit) in selected.items():
        if lots > 0 and security not in original:
            return None, "buy_security_changed"
        if lots > 0 and limit != original[security][1]:
            return None, "buy_limit_changed"

    scale = UNIT_INTERVAL
    for security, (lots, limit) in original.items():
        if lots < 0:
            continue
        selected_lots, _ = selected.get(security, (0, limit))
        if selected_lots > lots:
            return None, "buy_volume_increased"
        interval = (
            _Interval(ONE, ONE) if selected_lots == lots
            else _Interval(Fraction(selected_lots, lots), Fraction(selected_lots + 1, lots), True, False)
        )
        scale = _intersect(scale, interval)
        if scale is None:
            return None, "no_exact_scale_for_lots"
    return scale, "matched_lots"


def _matching_reserve(scale, cash, nav, buy_cost):
    if scale is None:
        return None
    if not buy_cost:
        return UNIT_INTERVAL
    # При насыщении соответствующее ограничение на резерв пропадает
    unrestricted_lower = scale.upper == ONE and scale.upper_inclusive
    unrestricted_upper = scale.lower == ZERO and scale.lower_inclusive
    lower = ZERO if unrestricted_lower else (cash - buy_cost * scale.upper) / nav
    upper = ONE if unrestricted_upper else (cash - buy_cost * scale.lower) / nav
    reserve = _Interval(
        lower, upper, unrestricted_lower or scale.upper_inclusive,
        unrestricted_upper or scale.lower_inclusive,
    )
    return _intersect(UNIT_INTERVAL, reserve)


def matching_intervals(states, fee_bps=3):
    """Найти общие интервалы доли резерва NAV и масштаба для заданных лотов.

    В каждом состоянии нужны cash, nav, orders и selected_orders. Обе доли
    лежат в [0, 1]. Границы возвращаются точными дробями.
    """
    fee = _fee_rate(fee_bps)
    reserve_intersection = scale_intersection = UNIT_INTERVAL
    state_intervals = []
    for state in states:
        nav = _nav(state["nav"])
        cash = Fraction(str(state["cash"]))
        original = _orders(state["orders"])
        selected = state["selected_orders"]
        scale, reason = _matching_scale(original, None if selected is None else _orders(selected))
        buy_cost = _full_buy_cost(original, fee)
        reserve = _matching_reserve(scale, cash, nav, buy_cost)
        reserve_intersection = _intersect(reserve_intersection, reserve)
        scale_intersection = _intersect(scale_intersection, scale)
        state_intervals.append({
            "reserve_fraction_of_nav": _render(reserve),
            "constant_scale": _render(scale),
            "full_buy_cost": str(buy_cost),
            "reason": reason,
        })
    if not state_intervals:
        raise ValueError("Нужно хотя бы одно сравниваемое состояние")
    return {
        "reserve_fraction_of_nav": _render(reserve_intersection),
        "constant_scale": _render(scale_intersection),
        "state_intervals": state_intervals,
    }
