"""Точные аналитические цели Марковица для двух учебных бумаг"""

from fractions import Fraction


MARKS_CENTS = (1000, 2000)
MARKS_MICRO = (10_000_000, 20_000_000)
CAP = Fraction(1, 10)
FEE = Fraction(3, 10_000)
NEUTRAL_VARIANCE = Fraction(1, 2500)
FIXED_RISK = 10


def _validate(nav, old, codes):
    if nav is None or old is None or codes is None:
        raise ValueError("UNKNOWN: отсутствует NAV, позиция или код")
    if type(nav) is not int or nav <= 0:
        raise ValueError("STOP: NAV должен быть положительным целым")
    if type(old) is not tuple or len(old) != 2:
        raise ValueError("STOP: позиция должна быть кортежем из двух количеств")
    if None in old:
        raise ValueError("UNKNOWN: неизвестно прежнее количество")
    if any(type(q) is not int or q < 0 for q in old):
        raise ValueError("STOP: прежние количества должны быть неотрицательными целыми")
    if sum(q * mark for q, mark in zip(old, MARKS_MICRO)) > nav:
        raise ValueError("STOP: стоимость акций превосходит NAV")
    if type(codes) is not str or len(codes) != 2 or any(code not in "UND" for code in codes):
        raise ValueError("STOP: ожидались два кода U, N или D")


def target_at_risk(nav, old, codes, risk):
    """Проверенный аналитический кандидат для учебного диапазона риска от 1 до 20"""
    _validate(nav, old, codes)
    if risk is None:
        raise ValueError("UNKNOWN: коэффициент риска отсутствует")
    if type(risk) not in (int, Fraction) or not 1 <= risk <= 20:
        raise ValueError("STOP: коэффициент риска должен быть точным числом от 1 до 20")
    hold_cap = min(CAP, FEE / (risk * NEUTRAL_VARIANCE))
    targets = []
    for quantity, mark, code in zip(old, MARKS_MICRO, codes):
        if code == "D":
            targets.append(0)
        elif code == "U":
            targets.append((nav * CAP) // mark)
        elif quantity * mark <= nav * hold_cap:
            targets.append(quantity)
        else:
            targets.append((nav * hold_cap) // mark)
    return tuple(targets)


def target(nav, old, codes):
    """Возвращает два целых количества в порядке A, B"""
    return target_at_risk(nav, old, codes, FIXED_RISK)
