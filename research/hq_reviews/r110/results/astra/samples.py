"""Пример на момент сигнала и метка по состоянию на дату сборки"""

from fractions import Fraction


def _read(ret, key, end, u):
    value = ret(key, end, u)
    if value is not None and type(value) is not Fraction:
        raise ValueError("STOP ret")
    return value


def sample(key, t, h, asof, member, ret):
    """Вернуть (история на t, метка на asof) либо None при отсутствии признака"""
    if not isinstance(key, str) or not key or not callable(member) or not callable(ret):
        raise ValueError("STOP key or source")
    if any(type(x) is not int for x in (t, h, asof)) or not 0 <= t <= asof <= 599 or h < 1:
        raise ValueError("STOP t/h/asof")
    if t < h:
        return None
    flag = member(key, t)
    if flag is None:
        return None
    if type(flag) is not int or flag not in (0, 1):
        raise ValueError("STOP member")
    if flag == 0:
        return None

    history = []
    for end in range(t - h + 1, t + 1):
        x = _read(ret, key, end, t)
        if x is None:
            return None
        history.append(x)
    label = _read(ret, key, t + 1, asof) if t < asof else None
    return tuple(history), label
