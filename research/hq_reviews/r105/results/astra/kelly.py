"""Аналитические цели Келли для восьми независимых знаков по PLAN R105"""

from fractions import Fraction


MICRO_PER_CENT = 10_000
FEE = Fraction(3, 10_000)


def _require(value, name, kind):
    if value is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(value) is not kind:
        raise ValueError(f"STOP {name} type")


def _positive(value, name):
    _require(value, name, int)
    if value <= 0:
        raise ValueError(f"STOP {name} range")


def _amount(nav, values, outside):
    """Цель одного выпуска в миллионных USD на замкнутых отрезках изломов"""
    ordered = sorted(values)
    total = outside + sum(ordered)
    if total > nav:
        raise ValueError("STOP old exceeds nav")

    # Слева от границы k старых сумм, справа 8-k, равенство допускается с обеих сторон
    prefix = 0
    left = 0
    roots = set()
    for k, right in enumerate([*ordered, nav]):
        candidate = (nav - FEE * (total - 2 * prefix)) / (10 + FEE * (2 * k - 8))
        if left <= candidate <= right:
            roots.add(candidate)
        prefix += right
        left = right
    if len(roots) != 1:
        raise ValueError("UNKNOWN Kelly boundary")
    return roots.pop()


def weights(nav, old, marks, selected):
    """Доли в NAV до комиссии. Вне восьмерки цель нулевая, выход платный"""
    _positive(nav, "nav")
    _require(old, "old", dict)
    _require(marks, "marks", dict)
    _require(selected, "selected", tuple)
    if len(selected) != 8:
        raise ValueError("STOP selected length")
    for group, keys in (("selected", selected), ("old", old)):
        for key in keys:
            _require(key, f"{group} key", str)
            if not key.strip():
                raise ValueError(f"STOP {group} empty key")
    if len(set(selected)) != 8:
        raise ValueError("STOP selected duplicate")

    inside = []
    outside = 0
    for key in sorted(set(selected).union(old)):
        _positive(marks.get(key), f"marks/{key}")
        if key in old:
            _positive(old[key], f"old/{key}")
        amount = old.get(key, 0) * marks[key] * MICRO_PER_CENT
        if key in selected:
            inside.append(amount)
        else:
            outside += amount
    share = _amount(nav, inside, outside) / nav
    return dict.fromkeys(sorted(selected), share)


def target(nav, old, marks, selected):
    """Восемь целых количеств по отметкам, включая нули"""
    shares = weights(nav, old, marks, selected)
    return {key: (share * nav) // (marks[key] * MICRO_PER_CENT)
            for key, share in shares.items()}
