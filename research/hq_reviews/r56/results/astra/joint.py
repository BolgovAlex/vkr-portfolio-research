"""Две координаты относительно Марковица при одной цене каждого выпуска"""

from collections.abc import Iterator
from fractions import Fraction as Q
from functools import cmp_to_key
from math import gcd

from values import MODELS, check, scope

LABEL = {1: "BOTH_GE_M", -1: "BOTH_LE_M"}


def dot(n, v):
    return n[0] * v[0] + n[1] * v[1]


def eval_point(p, segments, rates):
    return tuple(p[j] + Q(sum(v[j] * r for v, r in zip(segments, rates, strict=True)), 10000)
                 for j in (0, 1))


def usd(v):
    return dict(BM_usd=Q(v[0], 10**6), HM_usd=Q(v[1], 10**6))


def angle(a, b):
    # Верхняя половина от положительного направления оси X, затем нижняя
    lower_a = a[1] < 0 or (a[1] == 0 and a[0] < 0)
    lower_b = b[1] < 0 or (b[1] == 0 and b[0] < 0)
    if lower_a != lower_b:
        return int(lower_a) - int(lower_b)
    return a[1] * b[0] - a[0] * b[1]


def normals(segments):
    result = set()
    for x, y in segments:
        unit = gcd(x, y)
        if unit:
            result.update(((-y // unit, x // unit), (y // unit, -x // unit)))
    return sorted(result, key=cmp_to_key(angle))


def face(n, segments, radius, end):
    tangent = (-n[1], n[0]) if end else (n[1], -n[0])
    return tuple(radius if (dot(n, d), dot(tangent, d)) > (0, 0) else Q(0) for d in segments)


def boundary(p, segments, radius):
    for i, n in enumerate(normals(segments), 1):
        rates = face(n, segments, radius, True)
        yield dict(r=radius, vertex=i, normal_x=n[0], normal_y=n[1],
                   **usd(eval_point(p, segments, rates))), rates


def supports(p, segments, sense) -> Iterator[dict]:
    # Излом возникает при λ dx + (1 - λ) dy = 0
    weights = {Q(0), Q(1)} | {Q(y, y - x) for x, y in segments if x * y < 0}
    for t in sorted(weights):
        n = sense * t, sense * (1 - t)
        base = dot(n, p)
        gain = sum(max(0, dot(n, d)) for d in segments)
        needed = Q(0) if base >= 0 else Q(-10000 * base, gain) if gain else None
        yield dict(goal=LABEL[sense], weight_B=t, weight_H=1-t, origin_micro=base,
                   full_gain_micro=gain, lower_bp=needed,
                   possible="YES" if base + gain >= 0 else "NO")


def witness(p, segments, sense, t, radius):
    """Пересечение опорной грани с квадрантом, включая касание"""
    n = sense * t, sense * (1 - t)
    a = face(n, segments, radius, False)
    b = face(n, segments, radius, True)
    low, high = Q(0), Q(1)
    for x, y in zip(eval_point(p, segments, a), eval_point(p, segments, b), strict=True):
        if sense * (y - x) > 0:
            low = max(low, Q(-x, y - x))
        elif sense * (y - x) < 0:
            high = min(high, Q(-x, y - x))
        else:
            check(sense * x >= 0, "support face")
    check(low <= high, "joint quadrant")
    return tuple(x + low * (y - x) for x, y in zip(a, b, strict=True))


def joint_tables(names, books):
    b, h, m = (books[10, k] for k in MODELS)
    p = b.base - m.base, h.base - m.base
    segments = tuple((w - u, w - v) for u, v, w in zip(b.net, h.net, m.net, strict=True))
    info = scope(books, 10, "B-M,H-M")
    out = {k: [] for k in ("segments", "supports", "joint", "polygon")}
    for s, d in zip(names, segments, strict=True):
        out["segments"].append(dict(**info, symbol=s, origin_x_micro=p[0], origin_y_micro=p[1],
                                    dx_micro=d[0], dy_micro=d[1]))
    radii = [("FULL", Q(10000)), ("GRID_500", Q(500))]
    for sense in (1, -1):
        rows = list(supports(p, segments, sense))
        out["supports"].extend(info | r for r in rows)
        check(all(r["possible"] == "YES" for r in rows), "joint unreachable")
        binding = max(rows, key=lambda row: row["lower_bp"])
        indiv_h, indiv_b = rows[0]["lower_bp"], rows[-1]["lower_bp"]
        radius = binding["lower_bp"]
        t = binding["weight_B"]
        rates = witness(p, segments, sense, t, radius)
        point = eval_point(p, segments, rates)
        check(max(rates) == radius and min(rates) >= 0, "joint prices")
        check(all(sense * v >= 0 for v in point), "primal")
        check(binding["origin_micro"] + radius * binding["full_gain_micro"] / 10000 == 0, "dual")
        out["joint"].append(dict(**info, goal=LABEL[sense], B_only_bp=indiv_b, H_only_bp=indiv_h,
            max_individual_bp=max(indiv_b, indiv_h), r=radius, extra_bp=radius - max(indiv_b, indiv_h),
            weight_B=t, weight_H=1-t, **usd(point), **dict(zip(names, rates, strict=True))))
        radii.append((LABEL[sense], radius))
    for label, radius in radii:
        for vertex, rates in boundary(p, segments, radius):
            symbols = " ".join(s for s, r in zip(names, rates, strict=True) if r)
            out["polygon"].append(dict(**info, section=label, **vertex, at_radius=symbols))
    return out
