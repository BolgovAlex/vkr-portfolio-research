"""Точные границы отношения и наименьшие изменения цен"""

from fractions import Fraction as Q
from functools import cmp_to_key

from values import FEES, PAIRS, RADII, check, log_bp, scope, text

TARGETS = {1: "+delta", 0: "0", -1: "-delta"}
D = Q(201, 200)
DELTA = log_bp(D) / 6


def sign(x):
    return (x > 0) - (x < 0)


def side(u, v, s):
    """Знак u - v (201/200)^(s/6), в том числе для разностей коэффициентов"""
    if not s:
        return sign(u - v)
    if not v:
        return sign(u)
    ratio = Q(u, v)
    if ratio <= 0:
        return -sign(v)
    return sign(v) * sign(ratio ** 6 - D ** s)


def ordered(x, y, minimize):
    def slope(i):
        u, v = x.net[i], y.net[i]
        return (0, Q(u, v)) if v else (1, 0)
    active = (i for i in range(len(x.net)) if x.net[i] or y.net[i])
    return sorted(active, key=slope, reverse=minimize)


def extreme(x, y, r, indices, minimize):
    """Лучший из накопленных префиксов, при равенстве сохраняется кратчайший"""
    a, b = 10000 * x.base, 10000 * y.base
    best, count = Q(a, b), 0
    for k, i in enumerate(indices, 1):
        a -= r * x.net[i]
        b -= r * y.net[i]
        ratio = Q(a, b)
        if (ratio < best if minimize else ratio > best):
            best, count = ratio, k
    selected = set(indices[:count])
    drops = tuple(r if i in selected else 0 for i in range(len(x.net)))
    return best, drops


def direction(x, y, s, h):
    """Положительные вклады к порогу в убывающем порядке, затем по security_id"""
    def compare(i, j):
        return -h * side(x.net[i] - x.net[j], y.net[i] - y.net[j], s)
    useful = (i for i in range(len(x.net)) if h * side(x.net[i], y.net[i], s) > 0)
    return sorted(useful, key=cmp_to_key(compare))


def isolate(a, b, u, v, s, cap):
    """Изоляция R для выбранного направления. Проверки в целых и дробях"""
    def at(r):
        return side(10000 * a - r * u, 10000 * b - r * v, s)

    start, end = at(0), at(cap)
    if not start:
        return Q(0), Q(0)
    if start == end:
        return None, None
    if not end:
        return Q(cap), Q(cap)
    if s == 0:
        root = Q(10000 * (a - b), u - v)
        return root, root
    scale = 10 ** 10
    l, r = 0, cap * scale
    while r - l > 1:
        m = (l + r) // 2
        test = at(Q(m, scale))
        if not test:
            return Q(m, scale), Q(m, scale)
        if test == start:
            l = m
        else:
            r = m
    return Q(l, scale), Q(r, scale)


def reach(names, x, y, s, mode, cap) -> dict:
    a, b = x.base, y.base
    h = side(a, b, s)
    indices = list(range(len(names))) if mode == "UNIFORM" else direction(x, y, s, h)
    if not h:
        indices = []
    u = v = 0
    before = after = h
    chosen = []
    for i in indices:
        before = after
        u += x.net[i]
        v += y.net[i]
        chosen.append(names[i])
        after = side(10000 * a - cap * u, 10000 * b - cap * v, s)
        if mode == "SPARSE" and h * after <= 0:
            break
    lo, hi = isolate(a, b, u, v, s, cap)
    kind = "ALREADY" if not h else "UNREACHABLE" if lo is None else "REACHED"
    row: dict = dict(target=TARGETS[s], target_bp=text(s * DELTA), mode=mode, cap_bp=cap,
                     result=kind, start_sign=h, cap_sign=after,
                     symbols=" ".join(chosen), x0_micro=a, y0_micro=b, u_micro=u, v_micro=v,
                     r_lo=lo, r_hi=hi)
    if mode == "SPARSE":
        row.update(previous_sign=before if chosen else None,
                   min_count=len(chosen) if lo is not None else None)
    else:
        for r in RADII:
            reached = h * side(10000 * a - r * u, 10000 * b - r * v, s) <= 0
            row[f"inside_{r}"] = "YES" if reached else "NO"
    return row


def pair_tables(names, books):
    out = {k: [] for k in ("comparisons", "limits", "vectors", "thresholds", "counts")}
    for fee in FEES:
        for pair in PAIRS:
            info = scope(books, fee, pair)
            x, y = books[fee, pair[0]], books[fee, pair[2]]
            mark, base = Q(x.mark, y.mark), Q(x.base, y.base)
            out["comparisons"].append(dict(**info, mark_ratio=mark, exit_ratio=base,
                mark_bp=text(log_bp(mark)), exit_bp=text(log_bp(base)),
                change_bp=text(log_bp(base / mark)), delta_bp=text(DELTA),
                exit_minus_delta_bp=text(log_bp(base) - DELTA),
                exit_plus_delta_bp=text(log_bp(base) + DELTA)))
            orders = {label: ordered(x, y, label == "min") for label in ("min", "max")}
            for r in RADII:
                uniform = Q(10000 * x.base - r * sum(x.net), 10000 * y.base - r * sum(y.net))
                row: dict = dict(**info, r=r, uniform_bp=text(log_bp(uniform)), uniform_ratio=uniform)
                for label in ("min", "max"):
                    ratio, drops = extreme(x, y, r, orders[label], label == "min")
                    vector_id = f"{pair}_{fee}_{r}_{label}"
                    row[label + "_bp"] = text(log_bp(ratio))
                    row[label + "_ratio"] = ratio
                    row[label + "_vector"] = vector_id
                    a, b = x.value(drops), y.value(drops)
                    check(ratio == Q(a, b), vector_id)
                    out["vectors"].append(dict(**info, r=r, vector_id=vector_id,
                        x_micro=a, y_micro=b, **dict(zip(names, drops, strict=True))))
                check(row["min_ratio"] <= uniform <= row["max_ratio"], "uniform")
                out["limits"].append(row)
            for s in TARGETS:
                box = reach(names, x, y, s, "BOX", 10000)
                same = reach(names, x, y, s, "UNIFORM", 10000)
                for result in (box, same):
                    result.update(extra_lo=None, extra_hi=None)
                if same["r_lo"] is not None:
                    check(box["r_lo"] is not None, "uniform subset")
                    same.update(extra_lo=same["r_lo"] - box["r_hi"], extra_hi=same["r_hi"] - box["r_lo"])
                out["thresholds"].extend([info | box, info | same])
                for cap in (100, 500):
                    out["counts"].append(info | reach(names, x, y, s, "SPARSE", cap))
    return out
