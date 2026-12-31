"""Арифметический бюджет целого количества R130"""

from decimal import Decimal
from fractions import Fraction

from r129.results.sol_2.api import lots


def _fraction(value, label):
    if type(value) not in (int, float, str, Decimal, Fraction):
        raise ValueError(f"{label} должно быть конечным числом")
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        raise ValueError(f"{label} должно быть конечным числом") from None


def prepare_prices(signal, w, frame):
    """Проверить ключи и взять условные цены из первого кадра R129"""
    if not isinstance(w, dict):
        raise ValueError("Нужен словарь весов исходных меток")
    weights = {ticker: _fraction(weight, "Вес") for ticker, weight in w.items()}
    return weights, lots(signal, weights, frame)


def budget_at(w, entries, capital):
    """Разделить капитал при уже сверенных весах и ценах назначения"""
    amount = _fraction(capital, "Капитал")
    if amount <= 0:
        raise ValueError("Капитал должен быть положительным")
    cash = 1 - sum(w.values(), Fraction(0))
    unpriced = rounding = whole = Fraction(0)
    quantities = {}
    for ticker, weight in w.items():
        price = entries[ticker]["price"]
        if not weight:
            quantity = 0
        elif price is None:
            quantity = None
            unpriced += weight
        else:
            quantity = (amount * weight) // price
            used = quantity * price / amount
            whole += used
            rounding += weight - used
        quantities[ticker] = quantity
    return {"cash": cash, "unpriced": unpriced, "rounding": rounding, "whole": whole, "quantities": quantities}


def budget(signal, w, frame, capital):
    """Вернуть точные доли капитала и целые пределы по всем исходным меткам"""
    weights, entries = prepare_prices(signal, w, frame)
    return budget_at(weights, entries, capital)


def capital_limit(w, entries):
    """Точный порог при полном покрытии и известная нижняя граница иначе"""
    known = [
        entries[ticker]["price"] / weight
        for ticker, weight in w.items() if weight and entries[ticker]["price"] is not None
    ]
    positive = sum(weight > 0 for weight in w.values())
    if not positive:
        return {"status": "EMPTY", "minimum": None, "lower_bound": None}
    lower = max(known, default=None)
    if len(known) == positive:
        return {"status": "EXACT", "minimum": lower, "lower_bound": lower}
    return {"status": "LOWER_BOUND" if known else "UNKNOWN", "minimum": None, "lower_bound": lower}
