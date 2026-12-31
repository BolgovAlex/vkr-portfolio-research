"""Точные пороги целого количества и независимая сверка с size_at"""

from fractions import Fraction

BP = 10_000
ZERO = Fraction(0)
FEE = Fraction(3, BP)


class ReserveError(ValueError):
    """Известная покупка и комиссия не покрываются свободным остатком"""


def _exact(value):
    return value if isinstance(value, Fraction) else Fraction(str(value))


def lot_at(budget, price, bp):
    """Целое количество независимо от способа пересчета NAV в size_at"""
    budget, bp = _exact(budget), _exact(bp)
    price = None if price is None else _exact(price)
    if budget < 0 or bp < 0 or (price is not None and price <= 0):
        raise ValueError("Неверный бюджет, ставка или цена")
    if budget == 0:
        return 0
    if price is None:
        return None
    return budget // (price * (1 + Fraction(bp) / BP))


def first_drop_bp(budget, price):
    """При касании порога сохраняется количество при нулевой ставке"""
    initial = lot_at(budget, price, 0)
    if not initial:
        return None
    return BP * (_exact(budget) / (_exact(price) * initial) - 1)


def verify_point(weights, prices, nav, bp, result):
    """Сверить точные штуки, неизвестный бюджет и фактически оплаченный номинал"""
    if nav <= 0 or weights.keys() != prices.keys() or weights.keys() != result["quantities"].keys():
        raise ValueError("Несовместимый состав или капитал")
    factor = 1 + Fraction(bp) / BP
    whole = unpriced = ZERO
    for key, weight in weights.items():
        price = prices[key]
        quantity = lot_at(weight * nav, price, bp) if weight else 0
        if result["quantities"][key] != quantity:
            raise ValueError("Количество расходится с прямой формулой")
        if quantity is None:
            unpriced += weight
        elif quantity:
            whole += quantity * price * factor / nav

    target = sum(weights.values(), ZERO)
    expected = {
        "whole": whole, "unpriced": unpriced, "rounding": target - unpriced - whole,
        "cash": 1 - target, "buy_fee": FEE * whole,
        "reserve": 1 - unpriced - whole * (1 + FEE),
    }
    if any(result[key] != value for key, value in expected.items()):
        raise ValueError("Невязка номинала, комиссии или остатка")
    if expected["reserve"] < 0:
        raise ReserveError("Кассы без неизвестного бюджета не хватает на комиссию")
