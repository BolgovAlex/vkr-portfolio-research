"""B7. Полоса J2 на готовых binary64. Все проверки детерминированы."""

from itertools import chain
from math import inf, isfinite, nextafter, ulp
from sys import float_info


_E = 1e-9
_U = ulp(0.0)
_MIN = float_info.min
_MAX = float_info.max


def _units(x):
    """Число единиц 2^-1074 по точному двоичному отношению."""
    n, den = x.as_integer_ratio()
    return n << (1075 - den.bit_length())


def _scales():
    # От младшего поднормального до старшей степени двойки включительно.
    for k in range(-1074, 1024):
        yield 2.0**k
    yield nextafter(_MIN, 0.0)
    yield nextafter(_MAX, 0.0)


def _fixed():
    # При d = e + 2 ulp(e) число G = d + e представимо в точности.
    special = (nextafter(_E, inf), _E + 2 * ulp(_E), 2 * _E, _MAX)
    for d in chain(special, _scales()):
        if d > _E:
            yield d, _E


def _varying():
    for e in _scales():
        yield nextafter(e, inf), e
        if _U < e <= _MAX / 2:
            yield 2 * e, e


def _maxima(d, e):
    # Сложение задает только центр сетки. Членство проверяется иначе.
    for center in (d, d + e, d + d, _MAX):
        for g in (nextafter(center, 0.0), center, nextafter(center, inf)):
            if d <= g <= _MAX:
                yield g


def _compare(pairs):
    thresholds = set()
    counts = dict(
        cases=0, inside=0, boundary=0, sterbenz=0, rounded=0,
        subnormal_e=0, subnormal_d=0, subnormal_gap=0, max_g=0,
    )
    for d, e in pairs:
        thresholds.add(e)
        di, ei = _units(d), _units(e)
        if not (isfinite(d) and di > ei > 0):
            raise AssertionError((d, e))
        for g in sorted(set(_maxima(d, e))):
            exact = _units(g) - di
            gap = g - d
            rounded = _units(gap) != exact
            close = exact <= di  # 2*d >= G, без округления и переполнения.
            if (close and rounded) or (not close and gap < d):
                raise AssertionError(("subtraction", g, d, e))
            if (gap <= e) != (exact <= ei):
                raise AssertionError(("band", g, d, e))
            counts["cases"] += 1
            counts["inside"] += exact <= ei
            counts["boundary"] += exact == ei
            counts["sterbenz"] += close
            counts["rounded"] += rounded
            counts["subnormal_e"] += e < _MIN
            counts["subnormal_d"] += d < _MIN
            counts["subnormal_gap"] += 0 < gap < _MIN
            counts["max_g"] += g == _MAX
    counts["thresholds"] = len(thresholds)
    return counts


def _false_inclusion(g, d, e, observed):
    if not observed or _units(g) - _units(d) <= _units(e):
        raise AssertionError((g, d, e, observed))
    return dict(G=g.hex(), d=d.hex(), e=e.hex(), subtraction=(g - d).hex())


def check():
    """Итог воспроизводимого контроля. Любое расхождение прерывает запуск."""
    if not (
        float_info.radix == 2 and float_info.mant_dig == 53
        and float_info.rounds == 1 and _units(_U) == 1
        and _MIN - nextafter(_MIN, 0.0) == _U and _U + _U > _U
    ):
        raise ArithmeticError("Нужен binary64 с сохранением поднормальных чисел")

    # Контроли за пределами проверяемой формулы либо ее предпосылок.
    g = float.fromhex("0x1.000000044b830p+0")
    addition = _false_inclusion(g, 1.0, _E, g <= 1.0 + _E)
    g, d = nextafter(_E, inf), 3 * 2.0**-84
    no_filter = _false_inclusion(g, d, _E, g - d <= _E)
    g = _MIN + 2 * _U
    # Имитация FTZ только на выходе вычитания, режим процессора не меняется.
    flushed = 0.0 if 0 < g - _MIN < _MIN else g - _MIN
    ftz = _false_inclusion(g, _MIN, _U, flushed <= _U)
    return {
        "fixed": _compare(_fixed()),
        "varying": _compare(_varying()),
        "false_inclusions": {
            "addition": addition,
            "no_strict_filter": no_filter,
            "simulated_ftz": ftz,
        },
    }
