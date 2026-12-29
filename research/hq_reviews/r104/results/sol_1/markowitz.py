"""Точные учебные цели Марковица по текущим отметкам TEST_A и TEST_B"""

MICRO_PER_CENT = 10_000
U_CAP = (1, 10)
N_CAP = (3, 40)


def _validate(nav, old, codes, marks):
    if any(value is None for value in (nav, old, codes, marks)):
        raise ValueError("UNKNOWN: отсутствует NAV, позиция, код или отметки")
    if type(nav) is not int or nav <= 0:
        raise ValueError("STOP: NAV должен быть положительным целым")
    if type(old) is not tuple or len(old) != 2:
        raise ValueError("STOP: позиция должна быть кортежем из двух количеств")
    if type(marks) is not tuple or len(marks) != 2:
        raise ValueError("STOP: отметки должны быть кортежем из двух цен")
    if None in old or None in marks:
        raise ValueError("UNKNOWN: неизвестно прежнее количество или текущая отметка")
    if any(type(q) is not int or q < 0 for q in old):
        raise ValueError("STOP: прежние количества должны быть неотрицательными целыми")
    if any(type(mark) is not int or mark <= 0 for mark in marks):
        raise ValueError("STOP: отметки должны быть положительными целыми в центах")
    if sum(q * mark for q, mark in zip(old, marks)) * MICRO_PER_CENT > nav:
        raise ValueError("STOP: стоимость акций превосходит NAV")
    if type(codes) is not str or len(codes) != 2 or any(code not in "UDN" for code in codes):
        raise ValueError("STOP: ожидались два кода U, D или N")


def target(nav, old, codes, marks):
    """Возвращает кортеж целых целевых количеств в порядке A, B"""
    _validate(nav, old, codes, marks)
    targets = []
    for quantity, code, mark in zip(old, codes, marks):
        if code == "D":
            targets.append(0)
            continue

        numerator, denominator = N_CAP if code == "N" else U_CAP
        amount = nav * numerator
        lot = mark * MICRO_PER_CENT * denominator
        if code == "N" and quantity * lot <= amount:
            targets.append(quantity)
        else:
            targets.append(amount // lot)
    return tuple(targets)
