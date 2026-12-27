"""Чувствительность к гипотетическим весам. Исходные веса всегда 1, 4, 4 из 9"""

from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
from math import prod

from adapter import COUNTS, KEYS, _ln

WEIGHTS = tuple(Q(n, 9) for n in COUNTS)
BASE = Q(5, 4)
TRIANGLE = [tuple(Q(i == j) for j in range(3)) for i in range(3)]


def dot(scores, weights):
    return sum(a*b for a, b in zip(scores, weights))


def exact_scores(ratios):
    """Точный масштаб ln(5/4), если отношения действительно степени 5/4"""
    powers = []
    for r in ratios:
        if r <= 0:
            raise ValueError("нужно положительное отношение")
        n, d = r.numerator, r.denominator
        e = 0
        while n % 5 == 0:
            n //= 5
            e += 1
        while d % 5 == 0:
            d //= 5
            e -= 1
        if BASE**e != r:
            return None
        powers.append(e)
    return tuple(powers)


def _distance(start, product_left, spread):
    # После целых переносов остается ln(product_left)/9
    # Последнее приращение делит этот остаток на ln(spread)
    with localcontext(Context(prec=96, rounding=ROUND_HALF_EVEN)):
        result = Decimal(start)/9
        if product_left != 1:
            result += _ln(product_left)/(9*_ln(spread))
        return format(result, ".12f")


def boundary(x, y) -> dict:
    """Ближайшая ничья при переносе массы, включая грани симплекса"""
    if None in x or None in y:
        return dict(status="UNKNOWN", reason="отсутствует исход", distance=None)
    if 0 in x or 0 in y:
        return dict(status="UNDEFINED", reason="нулевой капитал", distance=None)
    ratios = tuple(Q(a, b) for a, b in zip(x, y))
    scores = exact_scores(ratios)
    aggregate = prod(r**n for r, n in zip(ratios, COUNTS))
    sign = (aggregate > 1) - (aggregate < 1)
    common = dict(sign=sign, powers=scores)
    if not sign:
        return dict(**common, status="TIE", distance="0.000000000000", exact="0",
                    weights=list(map(str, WEIGHTS)), moves=[])
    # Обращение отношений при исходном отставании делает задачу односторонней
    oriented = [r**sign for r in ratios]
    sink = min(range(3), key=oriented.__getitem__)
    if oriented[sink] > 1:
        return dict(**common, status="IMPOSSIBLE", distance=None,
                    reason="строго один знак во всех режимах")
    amounts: list[int] = list(COUNTS)
    moved, moves = 0, []
    left = aggregate**sign
    for donor in sorted(range(3), key=oriented.__getitem__, reverse=True):
        spread = oriented[donor]/oriented[sink]
        if spread == 1:
            break
        after = left/spread**amounts[donor]
        if after <= 1:
            data = dict(**common, status="BOUNDARY", distance=_distance(moved, left, spread),
                        can_reverse=oriented[sink] < 1, moves=moves,
                        last=dict(source=donor, target=sink, product_left=str(left),
                                  spread=str(spread), previous_mass=str(Q(moved, 9))))
            if scores is not None:
                # Здесь измеряем переносы в девятых, единицу возвращаем на выходе
                step = Q(dot(scores, amounts), scores[donor]-scores[sink])
                final = list(map(Q, amounts))
                final[sink] += step
                final[donor] -= step
                weights = tuple(Q(v, 9) for v in final)
                distance = Q(moved+step, 9)
                tv = sum(abs(u-v) for u, v in zip(weights, WEIGHTS))/2
                if min(weights) < 0 or sum(weights) != 1 or dot(scores, weights) or tv != distance:
                    raise AssertionError((scores, weights, distance))
                data.update(exact=str(distance), weights=list(map(str, weights)))
            return data
        left = after
        moves.append(dict(source=donor, target=sink, mass=str(Q(amounts[donor], 9))))
        moved += amounts[donor]
        amounts[sink] += amounts[donor]
        amounts[donor] = 0
    raise AssertionError("не достигнута существующая граница")


def distances(accounts):
    return {k: boundary(accounts[k[0]], accounts[k[2]]) for k in KEYS}


def cut(points, axis):
    """Пересечение многоугольника с замкнутой полуплоскостью"""
    out = []
    for a, b in zip(points, points[1:]+points[:1]):
        u, v = dot(axis, a), dot(axis, b)
        if u >= 0:
            out.append(a)
        if u*v < 0:
            out.append(tuple(x+(y-x)*u/(u-v) for x, y in zip(a, b)))
    return out


def slices(axis):
    result = []
    for j in range(3):
        others = (dot(axis, WEIGHTS)-axis[j]*WEIGHTS[j])/(1-WEIGHTS[j])
        result.append(str(others/(others-axis[j])) if others*axis[j] < 0 else None)
    return result


def geometry(pairs) -> dict:
    """Точное построение для примера со степенями одного множителя"""
    axes = {k: d["powers"] for k, d in pairs.items()}
    cuts = {k: slices(axis) for k, axis in axes.items()}
    region = cut(cut(TRIANGLE, axes["B-M"]), axes["B-H"])
    probes = {"reference": WEIGHTS, "inside_slices_only": (Q(6, 25), Q(3, 10), Q(23, 50)),
              "inside_region_only": (Q(3, 10), Q(1, 2), Q(1, 5))}
    points = {}
    for key, w in probes.items():
        signs = {k: str(dot(axis, w)) for k, axis in axes.items()}
        along = {}
        for j in range(3):
            point = [p*(1-w[j])/(1-WEIGHTS[j]) for p in WEIGHTS]
            point[j] = w[j]
            along[str(j)] = all(dot(axes[k], point) > 0 for k in ("B-M", "B-H"))
        points[key] = dict(weights=list(map(str, w)), scores=signs, one_at_a_time=along,
                           leader=all(Q(signs[k]) > 0 for k in ("B-M", "B-H")))
    groups = {"any_pair": KEYS, "B_lead": ("B-M", "B-H")}
    minima = {}
    for group, keys in groups.items():
        best = min(keys, key=lambda k: Q(pairs[k]["exact"]))
        minima[group] = dict(pair=best, mass=pairs[best]["exact"], weights=pairs[best]["weights"])
    return dict(powers=axes, critical=cuts, closure=[list(map(str, p)) for p in region],
                probes=points, minimum=minima)
