"""Сравнение денежной защиты и верхний предел номинала акций"""

from fractions import Fraction


FEE = Fraction(3, 10000)
STOCK_MAX = Fraction(4, 5)
ZERO = Fraction(0)


def stock_upper(demand, old, exit_value):
    """Решение S + f |S − old| <= 1 − demand − f exit_value"""
    capacity = 1 - demand - FEE * exit_value
    if capacity <= old:
        bound = (capacity - FEE * old) / (1 - FEE)
    else:
        bound = (capacity + FEE * old) / (1 + FEE)
    return min(STOCK_MAX, bound)


def compare(row):
    """Вход содержит только сведения сигнала и заранее рассчитанные планы"""
    flat = row["flat"]["plan"]
    guard = row["guard"]["plan"]
    danger = max(ZERO, row["D"] - flat["cash"]) if flat is not None else None
    if guard is None:
        upper = None
    else:
        upper = stock_upper(row["D"], sum(row["c"], ZERO), row["e"])
        if not ZERO <= guard["stock"] <= upper:
            raise ValueError("Защищенный номинал выше аналитической границы")
    return dict(
        unsafe=danger > 0 if danger is not None else None,
        shortfall=danger,
        extra_stock=flat["stock"] - guard["stock"] if flat is not None and guard is not None else None,
        upper=upper,
    )
