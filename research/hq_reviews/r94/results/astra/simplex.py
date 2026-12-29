"""Аналитические границы средних логарифмов. Перебора весов нет"""

from fractions import Fraction as Q
from itertools import combinations
from math import prod

from growth import YEARS, MODELS, PAIRS, ERROR, bp, fmt, sign, order


ZERO, ONE = Q(0), Q(1)
BASIS = [tuple(Q(i == j) for j in range(3)) for i in range(3)]
W = tuple("w"+y for y in YEARS)


def dot(a, b):
    return sum(x*y for x, y in zip(a, b, strict=True))


def interpolate(left, right, t):
    return tuple((1-t)*a + t*b for a, b in zip(left, right, strict=True))


def crossing(a, b):
    """Функция (1-t)a+tb. Точка вне отрезка сохраняется, но не режет отрезок"""
    if a == b:
        return ("COINCIDENT" if not a else "PARALLEL"), None
    t = Q(a)/Q(a-b)
    if not t:
        return "AT_ZERO", t
    if t == 1:
        return "AT_ONE", t
    return ("INTERIOR" if 0 < t < 1 else "OUTSIDE"), t


def enclosed(a, b, t):
    """Проверка обусловленности порога по границам погрешности двух коэффициентов"""
    if t is None or t in (0, 1):
        return
    if abs(a-b) <= 2*ERROR or min(abs(a), abs(b)) <= ERROR:
        raise ArithmeticError("unresolved threshold")
    for x in (a-ERROR, a+ERROR):
        for y in (b-ERROR, b+ERROR):
            if abs(x/(x-y)-t) >= Q(1, 10**78):
                raise ArithmeticError("unstable threshold")


def ranking(lines, t):
    return order({m: (1-t)*a + t*b for m, (a, b) in lines.items()})


def trace(lines):
    """Все отрезки и отдельные точки верхней огибающей, включая нижние ничьи"""
    cuts = {}
    points = {ZERO, ONE}
    for pair in PAIRS:
        l, r = (lines[m] for m in pair.split("-"))
        a, b = l[0]-r[0], l[1]-r[1]
        kind, t = crossing(a, b)
        cuts[pair] = (kind, t)
        if t is not None and 0 <= t <= 1:
            points.add(t)
    points = sorted(points)
    cells = []
    for i, t in enumerate(points):
        if i:
            u = points[i-1]
            cells.append(("OPEN", u, t, ranking(lines, (u+t)/2)))
        cells.append(("POINT", t, t, ranking(lines, t)))
    return cuts, cells


def axes(annual):
    rows, pieces = [], []
    for i, y in enumerate(YEARS):
        j, k = (z for z in range(3) if z != i)
        # Общий множитель 1/2, на концах сравниваются точные произведения ростов
        ends = {m: (v[j]*v[k], v[i]**2) for m, v in annual.items()}
        lines = {m: (bp(a)/2, bp(b)/2) for m, (a, b) in ends.items()}
        cuts, cells = trace(lines)
        for kind, a, b, label in cells:
            pieces.append(dict(focus=y, kind=kind, start_weight=fmt(a, 24),
                               end_weight=fmt(b, 24), order=label, leaders=label.split(">")[0]))
        for p, (kind, t) in cuts.items():
            l, r = p.split("-")
            p0, p1 = (ends[l][s] / ends[r][s] for s in (0, 1))
            a, b = (lines[l][s] - lines[r][s] for s in (0, 1))
            if (sign(a), sign(b), sign(b-a)) != (sign(p0-1), sign(p1-1), sign(p1-p0)):
                raise ArithmeticError("endpoint precision")
            enclosed(a, b, t)
            at = before = after = ""
            event = kind
            if t is not None and 0 <= t <= 1:
                ix = next(n for n, c in enumerate(cells) if c[:2] == ("POINT", t))
                at = cells[ix][3].split(">")[0]
                before = cells[ix-1][3].split(">")[0] if ix else ""
                after = cells[ix+1][3].split(">")[0] if ix+1 < len(cells) else ""
                if l not in at:
                    event = "LOWER_TIE"
                elif before and after and before != after:
                    event = "LEADER_CHANGE"
                else:
                    event = "LEADER_TIE"
            rows.append(dict(focus=y, pair=p, product_zero_q=str(p0), product_one_q=str(p1),
                             at_zero_bp=fmt(a), at_one_bp=fmt(b), kind=kind,
                             weight="" if t is None else fmt(t, 24), event=event,
                             leader_before=before, leaders_at=at, leader_after=after))
    return rows, pieces


def checkpoints(annual):
    result = []
    for name, ix in [("EQUAL", (0, 1, 2))] + [
        ("OMIT_"+y, tuple(j for j in range(3) if j != i)) for i, y in enumerate(YEARS)
    ]:
        product = {m: prod(v[i] for i in ix) for m, v in annual.items()}
        weights = tuple(Q(i in ix, len(ix)) for i in range(3))
        scores = {m: bp(product[m])/len(ix) for m in MODELS}
        result.append(dict(case=name, **{k+"_q": str(w) for k, w in zip(W, weights)},
                           order=order(product), **{m+"_bp": fmt(scores[m]) for m in MODELS},
                           **{p+"_bp": fmt(scores[p[0]]-scores[p[2]]) for p in PAIRS},
                           **{p+"_sign": sign(product[p[0]]-product[p[2]]) for p in PAIRS}))
    return result


def annual_data(growth):
    annual = {m: tuple(growth[y, "YEAR"][m] for y in YEARS) for m in MODELS}
    coefs, ranges = {}, []
    for pair in PAIRS:
        l, r = pair.split("-")
        ratios = tuple(a/b for a, b in zip(annual[l], annual[r]))
        diffs = tuple(bp(a)-bp(b) for a, b in zip(annual[l], annual[r]))
        if any(sign(q-1) != sign(x) for q, x in zip(ratios, diffs)):
            raise ArithmeticError("year sign")
        coefs[pair] = diffs
        ranges.append(dict(pair=pair, **{"ratio_"+y+"_q": str(q) for y, q in zip(YEARS, ratios)},
                           **{"d"+y+"_bp": fmt(d) for y, d in zip(YEARS, diffs)},
                           min_bp=fmt(min(diffs)), max_bp=fmt(max(diffs)),
                           min_year=YEARS[ratios.index(min(ratios))], max_year=YEARS[ratios.index(max(ratios))],
                           uniform_sign="+" if min(ratios) > 1 else "-" if max(ratios) < 1 else "NO"))
    return annual, coefs, ranges


def clip(vertices, normal):
    """Пересечение многоугольника с замкнутой полуплоскостью в весах лет"""
    result = []
    for i, end in enumerate(vertices):
        start = vertices[i-1]
        a, b = dot(normal, start), dot(normal, end)
        if a*b < 0:
            result.append(interpolate(start, end, a/(a-b)))
        if b >= 0:
            result.append(end)
    return list(dict.fromkeys(result))


def regions(diff):
    polygons = {}
    for model in MODELS:
        points = BASIS
        for pair, line in diff.items():
            if model in pair:
                points = clip(points, line if model == pair[0] else tuple(-v for v in line))
        polygons[model] = points
    return polygons


def weights(point):
    return {k: fmt(v, 24) for k, v in zip(W, point)}


def triangle(diff):
    # На данных H строго выше M во всех вершинах. Тройные ничьи исключены на всем симплексе
    if min(diff["H-M"]) <= ERROR:
        raise ArithmeticError("H-M separation is required for these regions")
    polygons = regions(diff)
    vertices, ties, segments = [], [], {}
    for m, pts in polygons.items():
        if not pts:
            vertices.append(dict(book=m, region="EMPTY", vertex="", **dict.fromkeys(W, "")))
        for n, point in enumerate(pts, 1):
            vertices.append(dict(book=m, region="CLOSED", vertex=n, **weights(point)))
    for p, vector in diff.items():
        hits = {}
        for i, j in combinations(range(3), 2):
            a, b = vector[i], vector[j]
            if a*b < 0:
                t = a/(a-b)
                enclosed(a, b, t)
                hits[interpolate(BASIS[i], BASIS[j], t)] = YEARS[i]+"-"+YEARS[j]
            elif not a or not b:
                raise ArithmeticError("unexpected zero annual difference")
        segments[p] = list(hits)
        if not hits:
            ties.append(dict(pair=p, kind="EMPTY", edge="", **dict.fromkeys(W, "")))
        for point, edge in hits.items():
            ties.append(dict(pair=p, kind="LEAD_TIE" if p == "B-H" else "BELOW_H",
                             edge=edge, **weights(point)))
    return polygons, segments, vertices, ties
