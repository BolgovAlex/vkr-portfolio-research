"""Проверка рационального свидетельства без вызова поиска"""
from fractions import Fraction as Q
from math import floor

from .common import FEE, V, U, MODES, amount, require, same_keys

RADIUS = Q(1, 10**24)
GRID = 10**55


def check(ok, key, reason):
    require(ok, key, reason, "UNKNOWN")


def overlaps(x, y):
    return x[0] <= y[1] and y[0] <= x[1]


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


def contract(key, matrix, cap, x, free, anchor, inverse):
    """Сжатие на фиксированном кубе свободных долей"""
    n = len(free)
    require(len(inverse) == n and all(len(r) == n for r in inverse), key, "inverse shape", "UNKNOWN")
    C = [[amount(v, key) for v in r] for r in inverse]
    b = [[row[j]-row[anchor] for j in free] for row in matrix] if n else [[] for _ in matrix]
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
    if faces == {"hold"}:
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


def geometry(key, face, c, e):
    require(len(face) == len(c) == 16, key, "invalid face")
    check(all(t in ("zero", "buy", "hold", "cap+", "cap-") for t in face),
          key, "unsupported face")
    zeros = [j for j, t in enumerate(face) if t == "zero"]
    buys = [j for j, t in enumerate(face) if t == "buy"]
    sign = {j: (1 if t == "cap+" else -1) for j, t in enumerate(face) if t.startswith("cap")}
    dependent = len(sign) == len(zeros) == 8
    check(dependent or (buys and len(sign) < 8), key, "unsupported structure")
    # Чистый прирост всех активных долей плюс удвоенные продажи
    reduced = [i for i, label in enumerate(face) if label == "cap-"]
    intercept = e - sum(c) + 2 * sum(c[i] for i in zeros + reduced)
    slope = V - 2 * U * len(reduced)
    A = (1 - FEE * intercept) / (1 + FEE * slope)
    check(0 < A <= 1, key, "capital")
    fixed = [U*A if j in sign else v if face[j] == "hold" else Q(0) for j, v in enumerate(c)]
    return zeros, sign, buys, A, fixed


def certify(key, ids, matrix, c, e, candidate, sha):
    require(len(set(ids)) == len(ids) == 16 and len(matrix) == 60 and
            all(len(row) == 16 for row in matrix), key, "scenario dimensions")
    face = candidate["face"]
    zeros, sign, buys, A, x = geometry(key, face, c, e)
    free, anchor = buys[:-1], buys[-1] if buys else None
    center = candidate["center"]
    check(len(center) == len(free), key, "center shape")
    for j, v in zip(free, center):
        x[j] = amount(v, key)
    if anchor is not None:
        x[anchor] = V*A-sum(x)
    T = e+sum(abs(a-b) for a, b in zip(x, c))
    check(sum(x) == V*A and 1-FEE*T == A, key, "turnover or total")
    stats: dict
    gross, stats = contract(key, matrix, A, x, free, anchor, candidate["inverse"])
    q = avg_ratio([Q(1)]*60, gross)
    g = [avg_ratio(col, gross) for col in zip(*matrix)]
    k = V-len(sign)*U
    weighted = plus(q, *(scaled(U, g[j]) for j in sign))
    if anchor is not None:
        weighted = plus(weighted, scaled(k, g[anchor]))
    # Знак потолка входит в цену оборота и в множитель конкретного выпуска
    slope = k + U * sum(sign.values())
    check(slope == V - 2 * U * face.count("cap-"), key, "turnover slope")
    h = scaled(FEE/(1+FEE*slope), weighted)
    if anchor is not None:
        lam = plus(g[anchor], scaled(-1, h))
    else:
        left = max([Q(0)]+[g[j][1]+(h[1] if c[j] else -h[0]) for j in zeros])
        right = min(g[j][0]-scaled(sign[j], h)[1] for j in sign)
        check(left < right, key, "no strict dual window")
        lam = ((left+right)/2,)*2
        stats["dual_window"] = [left, right]
    check(h[0] > 0 and lam[0] > 0, key, "fee or total multiplier")
    bounds, margins, beta, alpha = [], [], [], []
    for j, name in enumerate(ids):
        row = key+(name,)
        radius = RADIUS*(len(free) if j == anchor else int(j in free))
        l, r = x[j]-radius, x[j]+radius
        check(0 <= l <= r <= U*A, row, "weight enclosure")
        d = plus(g[j], scaled(-1, lam))
        lower = upper = (Q(0), Q(0))
        margin = None
        if j in sign:
            upper = plus(d, scaled(-sign[j], h))
            check(upper[0] > 0 and sign[j]*(x[j]-c[j]) > 0, row, "cap multiplier or direction")
        else:
            check(r < U*A, row, "inactive cap")
            if face[j] == "hold":
                margin = h[0]-norm(d)
                check(l == r == c[j] > 0 and margin > 0, row, "strict hold")
            elif j in zeros:
                lower = plus(scaled(-1 if c[j] else 1, h), scaled(-1, d))
                check(l == r == 0 and lower[0] > 0, row, "lower multiplier")
            else:
                check(l > c[j] and overlaps(d, h), row, "interior purchase")
        bounds.append([l, r])
        margins.append(margin)
        beta.append(upper)
        alpha.append(lower)
    return dict(stats, interp=key[2], current=key[3], matrix_sha256=sha, face=face,
                center=center, inverse=candidate["inverse"], c=c, e=e, T=T, A=A, x=bounds,
                g=g, q=q, h=h, **{"lambda": lam}, beta=beta, alpha=alpha, hold_margin=margins,
                rank_pivots=rank(matrix, key), gross=gross)


def targets(key, ids, positions, nav, proofs):
    data = []
    for i, (name, (n, p)) in enumerate(positions.items()):
        records = {mode: (dict(face=v["face"][i], bounds=v["x"][i], hold_margin=v["hold_margin"][i])
                          if i < len(ids) else dict(face="exit", bounds=[0, 0]))
                   for mode, v in proofs.items()}
        status, quantity = cell(key+(name,), n, p, nav, records)
        data.append(dict(model=key[0], signal=key[1], security_id=name,
                         rule_status=status, target_shares=quantity))
    return data
