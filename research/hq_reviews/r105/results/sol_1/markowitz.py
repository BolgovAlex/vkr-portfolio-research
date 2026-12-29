"""Аналитические цели M для восьми учебных сценарных рядов R105"""

from fractions import Fraction


MICRO_PER_CENT = 10_000
FEE = Fraction(3, 10_000)
HOLD_LOW = Fraction(17, 200)
HOLD_HIGH = Fraction(9, 100)
ISSUE_CAP = Fraction(1, 10)
EQUITY_CAP = Fraction(4, 5)
WORST_RETURN = Fraction(-379, 2_000)


def _old_weights(nav, old, marks, selected):
    if any(value is None for value in (nav, old, marks, selected)):
        raise ValueError("UNKNOWN: отсутствует nav, old, marks или selected")
    if type(nav) is not int or nav <= 0:
        raise ValueError("STOP: nav должен быть положительным целым")
    if type(old) is not dict or type(marks) is not dict:
        raise ValueError("STOP: old и marks должны быть словарями")
    if type(selected) is not tuple or len(selected) != 8:
        raise ValueError("STOP: selected должен содержать восемь ключей кортежем")
    if None in selected or None in old:
        raise ValueError("UNKNOWN: отсутствует ключ в selected или old")
    if any(type(key) is not str or not key for key in (*selected, *old)):
        raise ValueError("STOP: ключи selected и old должны быть непустыми строками")
    if len(set(selected)) != len(selected):
        raise ValueError("STOP: повтор ключа в selected")
    for key, quantity in old.items():
        if quantity is None:
            raise ValueError(f"UNKNOWN: отсутствует остаток old[{key}]")
        if type(quantity) is not int or quantity <= 0:
            raise ValueError(f"STOP: old[{key}] должен быть положительным целым")
    for key in sorted(set(selected) | old.keys()):
        mark = marks.get(key)
        if mark is None:
            raise ValueError(f"UNKNOWN: отсутствует отметка marks[{key}]")
        if type(mark) is not int or mark <= 0:
            raise ValueError(f"STOP: marks[{key}] должна быть положительным целым числом центов")
    values = {key: quantity * marks[key] * MICRO_PER_CENT for key, quantity in old.items()}
    if sum(values.values()) > nav:
        raise ValueError("STOP: стоимость old по marks превышает nav")
    return {key: Fraction(value, nav) for key, value in values.items()}


def weights(nav, old, marks, selected):
    """Точные целевые доли от исходного NAV в порядке ключей"""
    initial = _old_weights(nav, old, marks, selected)
    goal = {
        key: min(HOLD_HIGH, max(HOLD_LOW, initial.get(key, 0)))
        for key in sorted(selected)
    }
    turnover = sum(abs(share - initial.get(key, 0)) for key, share in goal.items())
    turnover += sum(share for key, share in initial.items() if key not in goal)
    remaining = 1 - FEE * turnover
    equity = sum(goal.values())
    if equity > EQUITY_CAP * remaining or max(goal.values()) > ISSUE_CAP * remaining:
        raise ValueError("STOP: целевые доли нарушают потолок после комиссии")
    if remaining + WORST_RETURN * equity <= 0:
        raise ValueError("STOP: неположительный множитель капитала")
    return goal


def target(nav, old, marks, selected):
    """Целевые акции, округленные вниз по исходным отметкам"""
    return {
        key: (nav * share.numerator) // (share.denominator * marks[key] * MICRO_PER_CENT)
        for key, share in weights(nav, old, marks, selected).items()
    }
