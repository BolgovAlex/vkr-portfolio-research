"""Достижимые границы отношения стоимостей двух закрепленных решений"""

from fractions import Fraction
from itertools import combinations, product

from r173 import feed


_BPS = (1, 10, 100)
_SCALE = 10000


def _prefixes(left, right):
    pairs = sorted(
        ((v, w) for v, w in zip(left, right, strict=True) if v or w),
        key=lambda x: (x[1] == 0, Fraction(*x) if x[1] else feed.ZERO),
        reverse=True,
    )
    out = [(feed.ZERO, feed.ZERO)]
    for v, w in pairs:
        cumulative_v, cumulative_w = out[-1]
        out.append((cumulative_v + v, cumulative_w + w))
    return out


def _ratio_limits(g, prefixes, amount, charge):
    """Точные минимум по префиксам и максимум по дополнениям"""
    left, right = g
    low = high = left / right
    for v, w in prefixes:
        low = min(low, (left - charge * v) / (right - charge * w))
        high = max(high, (left - charge * (amount - v)) / (right - charge * (amount - w)))
    return low, high


def _difference(a, b):
    return tuple(x - y if x is not None and y is not None else None
                 for x, y in zip(a, b, strict=True))


def _safe_difference(a, b):
    diff = _difference(a, b)
    return not any(diff) or feed.exposed(diff)


def _publish(controls, bounds, baseline, gross, evaluated):
    """Фильтр опоры до округления, включая совместно раскрываемые разности"""
    known = tuple(values for values in (*baseline.values(), *gross.values()) if feed.exposed(values))
    candidates = {}
    for key, (low, high) in bounds.items():
        name, bp = key
        if controls[name][bp]["funded"] != evaluated:
            continue
        base = baseline[name]
        center = tuple((a + b) / 2 if a is not None and b is not None else None
                       for a, b in zip(low, high, strict=True))
        forms = (
            low, high, _difference(high, low), _difference(low, base), _difference(high, base),
            _difference(center, base),
        )
        if all(map(feed.exposed, forms)) and all(_safe_difference(a, b) for a, b in product(forms, known)):
            candidates[key] = forms

    blocked = set()
    for (a, left), (b, right) in combinations(candidates.items(), 2):
        if not all(_safe_difference(x, y) for x, y in product(left, right)):
            blocked.update((a, b))

    for (name, bp), (low, high, *_) in candidates.items():
        if (name, bp) not in blocked:
            controls[name][bp]["lower"] = feed.aggregate(low, _SCALE)
            controls[name][bp]["upper"] = feed.aggregate(high, _SCALE)


def slippage(rows):
    """Общая статистика R173 и открытые границы по ориентирам"""
    rows = tuple(rows)
    if len({row["day"][:7] for row in rows}) != len(rows):
        raise ValueError("Повтор календарного месяца")
    counts = feed.counts(rows)
    controls = {
        name: {str(bp): dict(lower=None, upper=None, funded=0, retained=0) for bp in _BPS}
        for name in feed.DECISIONS
    }
    bounds = {(name, bp): ([None] * len(rows), [None] * len(rows))
              for name, grid in controls.items() for bp in grid}
    baseline = {name: [None] * len(rows) for name in controls}
    gross = {name: [None] * len(rows) for name in controls}
    for i, row in enumerate(rows):
        if row["fit"] is None:
            continue
        pair = row["pair"]
        amount, fee, cash = (pair[key] for key in ("amount", "fee", "cash"))
        g, sides = pair["g"], pair["v"]
        if (
            any(x < 0 for side in sides for x in side)
            or any(sum(side, feed.ZERO) != amount for side in sides)
            or fee != feed.F * amount
            or cash != feed.ONE - amount - fee
            or cash < 0
            or min(g) <= 0
        ):
            raise ValueError("Невязка покупки или множителя")

        decisions = {name: feed.sign(row["choices"], name) for name in controls}
        raw_gross = feed.previous.spread(g[0] + fee, g[1] + fee)
        for name, sign in decisions.items():
            baseline[name][i] = sign * pair["d"]
            gross[name][i] = sign * raw_gross
        prefixes = _prefixes(*sides)
        for limit in _BPS:
            charge = (1 + feed.F) * Fraction(limit, _SCALE)
            extra = charge * amount
            if cash < extra:
                continue
            if min(g) <= extra:
                raise ValueError("Неположительная стоимость после наценки")

            bh_low, bh_high = _ratio_limits(g, prefixes, amount, charge)
            bp = str(limit)
            for name, sign in decisions.items():
                cell = controls[name][bp]
                cell["funded"] += 1
                if sign:
                    low, high = (bh_low, bh_high) if sign > 0 else (1 / bh_high, 1 / bh_low)
                    initial_diff = sign * (g[0] - g[1])
                    cell["retained"] += (initial_diff > 0 and low > 1) or (initial_diff < 0 and high < 1)
                    bounds[name, bp][0][i] = feed.previous.spread(low, feed.ONE)
                    bounds[name, bp][1][i] = feed.previous.spread(high, feed.ONE)
                else:
                    bounds[name, bp][0][i] = bounds[name, bp][1][i] = 0.0

    _publish(controls, bounds, baseline, gross, counts["evaluated"])
    return {**counts, "controls": controls}
