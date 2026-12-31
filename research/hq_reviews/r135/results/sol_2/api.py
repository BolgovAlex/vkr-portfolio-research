"""Чистый денежный контраст двух сохраненных проб R135"""

from math import fsum, isfinite, log, log1p

from r135 import feed


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _weighted(coefficients, returns, *, marked=False):
    terms = []
    missing = False
    for i, coefficient in enumerate(coefficients):
        if coefficient == 0:
            continue
        value = returns[i]
        if value is None:
            missing = True
            continue
        if not _number(value) or value < -1:
            raise ValueError("Недопустимый исход положительной доли или ненулевого коэффициента")
        terms.append(coefficient * (1 + value if marked else value))
    if missing:
        return None
    result = fsum(terms)
    if not isfinite(result):
        raise ValueError("Неконечный результат сравнения")
    return result


def compare(row, left, right):
    """Вернуть пять разностей слева минус справа, с собственной маской каждой метрики"""
    try:
        x, y = tuple(row["weights"][left]), tuple(row["weights"][right])
    except KeyError:
        raise ValueError("Веса одной из проб отсутствуют") from None
    returns, lost, fee = row["actual"], row["lost"], row["order"]["fee"]
    if len(x) != len(y) or len(returns) != len(x) or not all(_number(w) and w >= 0 for w in (*x, *y)):
        raise ValueError("Несовместимые веса и исходы")
    if not _number(fee) or not 0 <= fee < 1:
        raise ValueError("Недопустимая текущая комиссия")

    coefficients = tuple(a - b for a, b in zip(x, y))
    mass = value = None
    if lost is not None:
        if len(lost) != len(x) or any(flag not in (0, 1) for flag in lost):
            raise ValueError("Несовместимая маска переноса")
        outgoing = tuple(d if flag else 0.0 for d, flag in zip(coefficients, lost))
        mass = fsum(outgoing)
        value = _weighted(outgoing, returns, marked=True)

    simple = _weighted(coefficients, returns)
    left_move = _weighted(x, returns)
    right_move = _weighted(y, returns)
    a = None if left_move is None else 1 - fee + left_move
    b = None if right_move is None else 1 - fee + right_move
    if any(v is not None and not 0 < v < float("inf") for v in (a, b)):
        raise ValueError("Недопустимый множитель счета")
    growth = None
    if a is not None and b is not None and simple is not None:
        # Логарифм отношения через разность сохраняет малое действие
        growth = log1p(simple / b) if abs(simple) < b / 2 else log(a) - log(b)
    return dict(lost_mass=mass, lost_value=value, growth=growth, simple=simple,
                sale_fee=None if value is None else feed.FEE * value)
