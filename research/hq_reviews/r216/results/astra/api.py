"""Совместный порядок трех оценок на одном векторе сдвигов цен"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from itertools import permutations
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r216 import feed

BP = 10000


def _mix(a, b, weight):
    return {i: weight * a[i] + (1 - weight) * b[i] for i in a}


def _cuts(first, second):
    """Вес первой разности, свободный член и наклон по радиусу"""
    g, a = first
    h, b = second
    weights = {Q(0), Q(1)}
    weights.update(b[i] / (b[i] - a[i]) for i in a if a[i] * b[i] < 0)
    return [(t, t * g + (1 - t) * h, sum(map(abs, _mix(a, b, t).values()), Q()))
            for t in sorted(weights)]


def _radius(cuts):
    """Минимум для нестрогого порядка при неотрицательных ценах"""
    r = Q(0)
    for _, intercept, slope in cuts:
        if intercept < 0:
            if not slope or -intercept > slope:
                return None
            r = max(r, -intercept / slope)
    return r


def _optimum(cuts, r):
    return min((intercept + r * slope, t) for t, intercept, slope in cuts)


def _sign(x):
    return (x > 0) - (x < 0)


def _value(line, z):
    intercept, a = line
    return intercept + sum(a[i] * z[i] for i in a)


def _witness(first, second, r, weight):
    """На свободных координатах приближаем разность двух запасов к нулю"""
    a, b = first[1], second[1]
    mixed = _mix(a, b, weight)
    z = {i: r * _sign(k) for i, k in mixed.items()}
    free = {i: a[i] - b[i] for i, k in mixed.items() if not k}
    scale = sum(map(abs, free.values()), Q())
    if scale:
        change = (_value(second, z) - _value(first, z)) / scale
        step = max(-r, min(r, change))
        z.update({i: step * _sign(k) for i, k in free.items()})
    return z


def _bp(r):
    return None if r is None else str(r * BP)


def _order(c, order):
    pairs = [left + "-" + right for left, right in zip(order, order[1:])]
    first, second = (feed.linear(c, pair) for pair in pairs)
    cuts = _cuts(first, second)
    bound = _radius([cuts[0], cuts[-1]])
    r = _radius(cuts)
    result = {
        "status": "NONE" if r is None else "OK",
        "rho_bp": _bp(r),
        "pair_bound_bp": _bp(bound),
        "pair_gap": bound is not None and (r is None or r > bound),
        "worst_usd": {
            str(s): str(_optimum(cuts, Q(s, BP))[0] / feed.USD) for s in feed.STRESS
        },
    }
    margin, t = _optimum(cuts, Q(1) if r is None else r)
    if r is None:
        feed.require(margin < 0, "сертификат невозможности")
        result.update(dual_weight=str(t), upper_at_10000_usd=str(margin / feed.USD))
    else:
        z = _witness(first, second, r, t)
        gaps = [_value(first, z), _value(second, z)]
        feed.require(min(gaps) == margin >= 0 and (not r or margin == 0)
                     and all(abs(v) <= r for v in z.values()), "совместная переоценка")
        if c["id"] == feed.FINAL:
            result.update(
                dual_weight=str(t),
                shifts_bp={i: str(v * BP) for i, v in z.items()},
                gaps_usd={k: str(v / feed.USD) for k, v in zip(pairs, gaps)},
            )
    return result


def ranking(c):
    """Слева в каждом ключе счет с наибольшей требуемой оценкой"""
    orders = {order: _order(c, order) for order in map("".join, permutations(feed.BOOKS))}
    return {"status": "OK", "orders": orders}


def _fmt(value, digits):
    if value is None:
        return "Недостижимо"
    q = Q(value)
    with localcontext() as ctx:
        ctx.prec = 50
        return format(D(q.numerator) / q.denominator, f".{digits}f").replace(".", ",")


def _panel(orders, radius):
    rows = []
    for order, v in sorted(orders.items()):
        rows.append([order, _fmt(v["pair_bound_bp"], 3), _fmt(v["rho_bp"], 3),
                     *[_fmt(v["worst_usd"][str(s)], 2) for s in feed.STRESS]])
    return {
        "title": "Какие порядки трех счетов допускают общие цены на 30.12.2020?",
        "answer": ("На 30.12.2020 при 1% сохраняется BHM. При 5% M еще не может стать "
                   "первым. Порог тройной ничьей - около " + _fmt(radius, 3) + " б.п."),
        "columns": ["Порядок", "По парам, б.п.", "Совместно, б.п.",
                    "Запас 1%, USD", "Запас 5%, USD", "Запас 10%, USD"],
        "rows": rows,
        "note": ("Слева больший капитал. Запас - максимум меньшей из соседних разностей. "
                 "Плюс дает строгий порядок, ноль допускает ничью, минус исключает порядок. "
                 "Позиции фиксированы, оценка 31 декабря неизвестна"),
    }


def study():
    inputs = feed.cases()
    cases = {c["id"]: ranking(c) for c in inputs}
    feed.require(len(cases) == len(inputs) == 13 and feed.FINAL in cases, "снимки")
    final = cases[feed.FINAL]["orders"]
    gaps = {day: [k for k, v in row["orders"].items() if v["pair_gap"]]
            for day, row in cases.items()}
    errors = {str(s): {} for s in feed.STRESS}
    for day, orders in gaps.items():
        for k in orders:
            row = cases[day]["orders"][k]
            for s in feed.STRESS:
                if Q(row["pair_bound_bp"]) <= s and Q(row["worst_usd"][str(s)]) < 0:
                    errors[str(s)].setdefault(day, []).append(k)

    # Все шесть слабых порядков достижимы тогда и только тогда, когда возможна общая ничья
    radii = [row["rho_bp"] for row in final.values()]
    threshold = None if None in radii else str(max(map(Q, radii)))
    summary = {
        "date": feed.FINAL,
        "triple_tie_bp": threshold,
        "false_orders_at_stress": errors,
        "rho_bp": {k: v["rho_bp"] for k, v in final.items()},
        "strict_orders": {str(s): [k for k, v in final.items()
                                   if Q(v["worst_usd"][str(s)]) > 0] for s in feed.STRESS},
        "pair_gaps": gaps,
        "gap_count": sum(map(len, gaps.values())),
        "date_count": len(cases),
    }
    return {"cases": cases, "summary": summary, "panel": _panel(final, threshold)}
