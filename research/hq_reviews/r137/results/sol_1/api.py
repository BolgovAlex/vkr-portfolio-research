"""Разложение готового пакета на сохраненные позиции и сделки"""

from math import fsum, isfinite


def structure(s, name, mode, method):
    """Доли входящего счета, без преобразования пакета и будущей цены"""
    c = s["c"]
    e = s["e"]
    v = s["plans"][name, mode][method]["v"]
    if len(c) != len(v) or not all(isfinite(x) and x >= 0 for x in (*c, *v, e)):
        raise ValueError("STRUCTURE_INPUT")
    kept = fsum(min(old, new) for old, new in zip(c, v, strict=True))
    bought = fsum(max(new - old, 0) for old, new in zip(c, v, strict=True))
    voluntary = fsum(max(old - new, 0) for old, new in zip(c, v, strict=True))
    return {
        "kept": kept,
        "bought": bought,
        "forced": e,
        "voluntary": voluntary,
        "turnover": fsum((bought, e, voluntary)),
    }
