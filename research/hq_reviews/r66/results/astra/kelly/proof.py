"""Проверка рационального свидетельства без вызова поиска"""
from fractions import Fraction as Q
from math import floor

from .common import FEE, V, U, MODES, Reject, amount, encode, require, same_keys
from .geometry import build, signature, dot, equations, recover, Refusal

RADIUS = Q(1, 10**24)
GRID = 10**55


def check(ok, key, reason):
    require(ok, key, reason, "UNKNOWN")


def scaled(a, x):
    return (a*x[0], a*x[1]) if a >= 0 else (a*x[1], a*x[0])


def plus(*intervals):
    return sum(x[0] for x in intervals), sum(x[1] for x in intervals)


def norm(x):
    return max(abs(x[0]), abs(x[1]))


def avg_ratio(coefficients, denominators, power=1):
    """Границы среднего с учетом знака числителя"""
    lo = hi = 0
    for v, (a, b) in zip(coefficients, denominators, strict=True):
        if v < 0:
            a, b = b, a
        lo += (v*GRID)//(b**power)
        hi -= (-v*GRID)//(a**power)
    return Q(lo, 60*GRID), Q(hi, 60*GRID)


def rank(rows, key):
    # Ненулевой минор по простому модулю подтверждает полный ранг над дробями
    p = 2147483647
    check(all(v.denominator % p for row in rows for v in row), key, "unproved rank denominator")
    a = [[x.numerator*pow(x.denominator, -1, p) % p for x in
          (v-w for v, w in zip(row, rows[0]))] for row in rows[1:]]
    pivots = []
    for j in range(16):
        i = next((t for t in range(j, len(a)) if a[t][j]), -1)
        check(i >= 0, key, "unproved rank")
        a[i], a[j] = a[j], a[i]
        pivots.append([i+1, a[j][j]])
        inv = pow(a[j][j], -1, p)
        for t in range(j+1, len(a)):
            factor = a[t][j]*inv % p
            a[t] = [(v-factor*w) % p for v, w in zip(a[t], a[j])]
    return pivots


def contract(key, matrix, point, space, inverse: list[list]):
    """Сжатие на фиксированном кубе свободных долей"""
    n = len(space.free)
    require(type(inverse) is list and len(inverse) == n and all(type(r) is list and len(r) == n for r in inverse), key, "inverse shape")
    C = [[amount(v, key) for v in r] for r in inverse]
    cap, *x = point
    b = [[dot((1, *row), col) for col in space.columns] for row in matrix]
    middle, gross = [], []
    for row, slope in zip(matrix, b):
        value = cap+sum(r*v for r, v in zip(row, x))
        radius = RADIUS*sum(map(abs, slope))
        check(value > radius, key, "nonpositive scenario capital")
        middle.append((value, value))
        gross.append((value-radius, value+radius))
    shift = lip = Q(0)
    for i, transform in enumerate(C):
        cb = [sum(a*v for a, v in zip(transform, t)) for t in b]
        shift = max(shift, norm(avg_ratio(cb, middle)))
        bound = 0
        for j in range(n):
            prod = avg_ratio([v*t[j] for v, t in zip(cb, b)], gross, 2)
            unit = int(i == j)
            bound += norm((unit-prod[1], unit-prod[0]))
        lip = max(lip, bound)
    radius = RADIUS if n else Q(0)
    slack = radius*(1-lip)-shift
    check(lip < 1 and slack >= 0, key, "contraction not proved")
    return gross, dict(dimension=n, radius=radius, shift_upper=shift, lip_upper=lip,
                       inclusion_slack=slack, gross_min=min(v[0] for v in gross))


def cell(key, held, price, nav, records):
    same_keys(key, records, MODES, "representation", "UNKNOWN")
    faces = {item["face"] for item in records.values()}
    require(len(faces) == 1, key, "conflicting faces")
    if faces in ({"hold"}, {"cap_hold"}):
        check(held > 0, key, "empty HOLD")
        for mode, item in records.items():
            w = held*price/nav
            if mode[1] == "binary64":
                w = Q(float(w))
            check(item["hold_margin"] > 0 and item["bounds"] == [w, w], key+mode, "strict kink")
        return "HOLD", held
    lo = min(v["bounds"][0] for v in records.values())*nav/price
    hi = max(v["bounds"][1] for v in records.values())*nav/price
    check(0 <= lo <= hi < floor(lo)+1, key, "no common share cell")
    return "CELL", floor(lo)


def affine_ranges(key, space, center, face, c, e):
    """Проверяем связанные границы на том же кубе, не разрывая связи A и x"""
    point = space.lift(center)
    A, *x = point
    bounds = space.box(center, [RADIUS]*len(center))
    turns = e + sum(abs(v-t) for v, t in zip(x, c))
    check(A == 1-FEE*turns and bounds[0][0] > 0, key, "absolute budget")
    for d in space.columns:
        require(d[0] + FEE*dot(face.sign, d[1:]) == 0, key, "budget tangent")
    for i, t in enumerate(c):
        lo, hi = bounds[i+1]
        item = key+(i+1,)
        side = 1 if lo > t else -1 if hi < t else 0 if lo == hi == t else None
        check(side == face.sign[i], item, "trade side or kink unproved")
        check(lo == hi == 0 if face.low[i] else lo > 0, item, "lower bound")
        gap = U*A - x[i]
        rad = RADIUS*sum(abs(U*d[0]-d[i+1]) for d in space.columns)
        check(gap == rad == 0 if face.cap[i] else gap > rad, item, "cap slack")
    gap = V*A - sum(x)
    rad = RADIUS*sum(abs(V*d[0]-sum(d[1:])) for d in space.columns)
    check(gap == rad == 0 if face.total else gap > rad, key, "total slack")
    return point, bounds, turns


def dual_map(key, c, e, face, space, gradient):
    """Аффинное поднятие градиента на пространстве N^T d = 0"""
    rows = equations(c, e, face)
    active = [(name, row) for name, row, _ in rows if name not in space.dependent]
    pivots = [i for i in range(17) if i not in space.free]
    n = len(pivots)
    require(len(active) == n, key, "independent row count")
    result = {}
    if space.dependent:
        # Фиксируем только лишние двойственные координаты, без выбора новой грани
        center = [(l+r)/2 for l, r in gradient]
        for j, v in zip(space.free, space.columns):
            center[j] -= dot(v, center)
        try:
            dual = recover(face, center[0], center[1:])
        except Refusal as err:
            raise Reject(key, "dependent dual/"+err.key, "UNKNOWN") from err
        for name in space.dependent:
            kind, _, index = name.partition("/")
            if kind == "total":
                value = dual.lam
            else:
                i = int(index)-1
                value = {"hold": dual.h*dual.z[i], "cap": dual.beta[i],
                         "zero": center[i+1]-dual.lam}[kind]
            result[name] = (value,) + (Q(0),)*17
    # M_I,P в транспонированном виде, справа свободный член и 17 коэффициентов
    aug = []
    for j in pivots:
        offset = -sum((row[j]*result[name][0] for name, row, _ in rows if name in result), Q())
        aug.append([row[j] for _, row in active] + [offset] + [Q(i == j) for i in range(17)])
    for i in range(n):
        k = next((k for k in range(i, n) if aug[k][i]), None)
        if k is None:
            raise Reject(key, "singular selected rows")
        aug[i], aug[k] = aug[k], aug[i]
        aug[i] = [v/aug[i][i] for v in aug[i]]
        for k in range(n):
            if k != i and aug[k][i]:
                aug[k] = [v-aug[k][i]*b for v, b in zip(aug[k], aug[i])]
    for (name, _), row in zip(active, aug):
        result[name] = tuple(row[n:])
    return result


def enclose(key, face, space, c, e, gradient, forms):
    """Точное тождество стационарности на ядре и знаки на всем интервале"""
    rows = equations(c, e, face)
    for j in range(17):
        tangent = space.columns[space.free.index(j)] if j in space.free else (0,)*17
        for t in range(18):
            lhs = sum(row[j]*forms[name][t] for name, row, _ in rows)
            rhs = 0 if not t else int(j == t-1)-tangent[t-1]
            require(lhs == rhs, key+(j,t), "stationarity lift identity")
    values = {name: plus((v[0], v[0]), *(scaled(a, d) for a, d in zip(v[1:], gradient)))
              for name, v in forms.items()}
    zero = Q(0), Q(0)
    h = scaled(FEE, values["budget"])
    lam = values.get("total", zero)
    check(h[0] > 0 and (not face.total or lam[0] > 0), key, "capital or total multiplier")
    alpha, beta, margins = [], [], []
    for i, old in enumerate(c, 1):
        item = key+(i,)
        low = values.get(f"zero/{i}", zero)
        upper = values.get(f"cap/{i}", zero)
        lower = scaled(-1, low)
        if face.low[i-1] and old == 0:
            lower = plus(lower, h)
        check(not face.low[i-1] or lower[0] > 0, item, "lower multiplier")
        check(not face.cap[i-1] or upper[0] > 0, item, "upper multiplier")
        margin = Q()
        if f"hold/{i}" in values:
            margin = h[0] - norm(values[f"hold/{i}"])
            check(margin > 0, item, "strict hold subgradient")
        alpha.append(lower)
        beta.append(upper)
        margins.append(margin)
    return dict(h=h, **{"lambda": lam}, beta=beta, alpha=alpha, hold_margin=margins,
                dual_forms=forms, dual_bounds=values)


def certify(key, ids, matrix, c, e, candidate, sha):
    require(len(set(ids)) == len(ids) == 16 and len(matrix) == 60 and
            all(len(row) == 16 and min(row) >= -1 for row in matrix), key, "scenario dimensions or values")
    labels, total = candidate["face"], candidate["total"]
    face, space = build(key, labels, total, c, e)
    sig = signature(space)
    for name, value in sig.items():
        require(encode(candidate[name]) == encode(value), key+(name,), "basis mismatch")
    raw = candidate["center"]
    require(type(raw) is list and len(raw) == space.dimension, key, "center shape")
    center = [amount(v, key) for v in raw]
    point, bounds, turnover = affine_ranges(key, space, center, face, c, e)
    gross, stats = contract(key, matrix, point, space, candidate["inverse"])
    q = avg_ratio([Q(1)]*60, gross)
    g = [avg_ratio(col, gross) for col in zip(*matrix)]
    forms = dual_map(key, c, e, face, space, [q, *g])
    dual = enclose(key, face, space, c, e, [q, *g], forms)
    return dict(stats, **dual, columns=space.columns, rank=space.rank, free=list(space.free), dependent=list(space.dependent),
                interp=key[2], current=key[3], matrix_sha256=sha, face=labels, total=total,
                center=raw, inverse=candidate["inverse"], c=c, e=e, T=turnover, A=bounds[0],
                x=[list(b) for b in bounds[1:]], g=g, q=q, rank_pivots=rank(matrix, key), gross=gross)


def targets(key, ids, positions, nav, proofs):
    same_keys(key, proofs, MODES, "representation", "UNKNOWN")
    require(list(positions)[:len(ids)] == list(ids), key, "position order")
    for mode, proof in proofs.items():
        old = [n*p/nav for n, p in positions.values()]
        if mode[1] == "binary64":
            old = [Q(float(v)) for v in old]
        require((proof["interp"], proof["current"]) == mode and proof["c"] == old[:len(ids)]
                and proof["e"] == sum(old[len(ids):], Q()), key+mode, "lot binding")
    data = []
    for i, (name, (n, p)) in enumerate(positions.items()):
        records = {mode: (dict(face=v["face"][i], bounds=v["x"][i], hold_margin=v["hold_margin"][i])
                          if i < len(ids) else dict(face="exit", bounds=[0, 0]))
                   for mode, v in proofs.items()}
        status, quantity = cell(key+(name,), n, p, nav, records)
        data.append(dict(model=key[0], signal=key[1], security_id=name,
                         rule_status=status, target_shares=quantity))
    return data
