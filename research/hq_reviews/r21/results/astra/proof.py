"""Certify a supplied face of the US prefix. No face search, no optimizer iterations."""
from fractions import Fraction as Q
from math import floor

from common import FEE, V, U, MODES, amount, require, same_keys

RADIUS = Q(1, 10**18)
GRID = 10**50


def span(pair, key):
    require(type(pair) is list and len(pair) == 2, key, "missing interval", "UNKNOWN")
    a, b = [amount(x, key) for x in pair]
    require(a <= b, key, "inverted interval")
    return a, b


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
    """Enclose the mean of signed coefficients divided by positive powers."""
    lo = hi = 0
    for v, (a, b) in zip(coefficients, denominators, strict=True):
        if v < 0:
            a, b = b, a
        lo += (v*GRID)//(b**power)
        hi -= (-v*GRID)//(a**power)
    return Q(lo, 60*GRID), Q(hi, 60*GRID)


def rank(rows, key):
    # A nonzero minor modulo the Mersenne prime proves rational column rank.
    p = 2147483647
    a = [[x.numerator*pow(x.denominator, -1, p) % p for x in
          (v-w for v, w in zip(row, rows[0]))] for row in rows[1:]]
    pivots = []
    for j in range(16):
        i = next((t for t in range(j, len(a)) if a[t][j]), None)
        check(i is not None, key, "unproved rank")
        a[i], a[j] = a[j], a[i]
        pivots.append([i+1, a[j][j]])
        inv = pow(a[j][j], -1, p)
        for t in range(j+1, len(a)):
            factor = a[t][j]*inv % p
            a[t] = [(v-factor*w) % p for v, w in zip(a[t], a[j])]
    return pivots


def contract(key, matrix, cap, x, free, anchor, inverse):
    """Check y -> y+C E[b/G] on one fixed cube around free coordinates."""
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


def certify(key, ids, outside, positions, nav, matrix, case):
    model, day, interpolation, rep = key
    check(case["status"] == "PASS", key, "missing certificate")
    require((case["model"], case["day"], case["ids"]) == (model, day, ids), key, "certificate identity")
    names = ids+outside
    current = []
    for k in names:
        n, price = positions[k]
        weight = n*price/nav
        current.append(weight if rep == "exact" else Q(float(weight)))
    require(len(case["current_weights"]) == len(names), key, "current vector length")
    for k, v, raw in zip(names, current, case["current_weights"]):
        require(v == amount(raw, key+(k,)), key+(k,), "current fraction changed", "UNKNOWN")
    exits = sum(current[16:], Q(0))
    c = current[:16]
    f = case["face"]
    require(len(f) == len(case["x_bounds"]) == len(case["beta_bounds"]) == 16,
            key, "missing coordinate", "UNKNOWN")
    for j, label in enumerate(f):
        require(label in ("hold", "zero", "buy", "upper_buy", "upper_sell"),
                key+(ids[j],), "unsupported face", "UNKNOWN")
    holds = [j for j in range(16) if f[j] == "hold"]
    zeros = [j for j in range(16) if f[j] == "zero"]
    caps = [j for j in range(16) if f[j].startswith("upper_")]
    buys = [j for j in range(16) if f[j] == "buy"]
    sign = {j: (-1 if f[j] == "upper_sell" else 1) for j in caps}
    dependent = len(caps) == len(zeros) == 8
    require(case["active_total"] is True and case["dependent_total"] is dependent,
            key, "constraint structure")
    check((model == "B" and dependent) or
          (model == "H" and buys and all(sign[j] == 1 for j in caps)),
          key, "face not covered by this proof")
    same_keys(key, case["margin"], (ids[j] for j in holds), "hold margin", "UNKNOWN")
    same_keys(key, case["zero_slack"], (ids[j] for j in zeros), "zero slack", "UNKNOWN")
    free = case["free_indices"]
    pivot = case["pivot_indices"]
    require(type(free) is list and type(pivot) is list and
            all(type(j) is int and 0 <= j < 16 for j in free+pivot), key, "basis index type")
    anchor = None if dependent else next((j for j in buys if j not in free), None)
    require((dependent or anchor is not None) and
            sorted(free) == [j for j in buys if j != anchor] and
            sorted(pivot) == sorted(caps+([] if dependent else [anchor])), key, "basis")
    # T = constant + rate*A. On the H face only purchases move above zero.
    constant = exits+sum(c[j] for j in zeros)
    if dependent:
        constant -= sum(sign[j]*c[j] for j in caps)
        rate = U*sum(sign.values())
    else:
        constant -= sum(c[j] for j in caps+buys+holds)
        rate = V
    capital = (1-FEE*constant)/(1+FEE*rate)
    turnover = constant+rate*capital
    check(0 < capital <= 1 and turnover >= exits, key, "fee or turnover")
    box = [span(v, key+(ids[j],)) for j, v in enumerate(case["x_bounds"])]
    x = [Q(0)]*16
    for j in caps:
        x[j] = U*capital
    for j in holds:
        x[j] = c[j]
    for j in free:
        x[j] = sum(box[j])/2
    if anchor is not None:
        x[anchor] = V*capital-sum(x)
    check(sum(x) == V*capital and exits+sum(abs(a-b) for a, b in zip(x, c)) == turnover,
          key, "face turnover or total")
    gross, stats = contract(key, matrix, capital, x, free, anchor, case["inverse"])
    q = avg_ratio([Q(1)]*60, gross)
    g = [avg_ratio(col, gross) for col in zip(*matrix)]
    # For H, interior purchases imply lambda+h=g_anchor. For B, 8u=v.
    k = V-len(caps)*U
    weighted = plus(q, *(scaled(U, g[j]) for j in caps))
    if not dependent:
        weighted = plus(weighted, scaled(k, g[anchor]))
    h = scaled(FEE/(1+FEE*(k+U*sum(sign.values()))), weighted)
    ref_lam = span(case["lambda_bounds"], key)
    require(ref_lam[0] > 0, key, "nonpositive total multiplier")
    if dependent:
        left = max([Q(0)]+[g[j][1]+(h[1] if c[j] else -h[0]) for j in zeros])
        right = min(g[j][0]-scaled(sign[j], h)[1] for j in caps)
        check(left < ref_lam[0] <= ref_lam[1] < right, key, "dependent dual window")
        value = sum(ref_lam)/2
        lam = (value, value)
        stats["dual_window"] = [left, right]
    else:
        lam = plus(g[anchor], scaled(-1, h))
    ref_h = span(case["h_bounds"], key)
    require(ref_h[0] > 0, key, "nonpositive fee derivative")
    check(h[0] > 0 and lam[0] > 0 and overlaps(lam, ref_lam) and
          overlaps(h, ref_h), key, "fee or total multiplier")
    info = {}
    for j, name in enumerate(ids):
        row = key+(name,)
        radius = RADIUS*(len(free) if j == anchor else int(j in free))
        l, r = x[j]-radius, x[j]+radius
        check(0 <= l <= r <= U*capital and overlaps((l, r), box[j]), row, "weight enclosure")
        b = span(case["beta_bounds"][j], row)
        require(b[0] >= 0, row, "negative name multiplier")
        d = plus(g[j], scaled(-1, lam))
        margin = zero = None
        if j in caps:
            beta = plus(d, scaled(-sign[j], h))
            require(b[0] > 0, row, "missing active name multiplier")
            check(beta[0] > 0 and overlaps(beta, b) and
                  sign[j]*(x[j]-c[j]) > 0, row, "cap multiplier or direction")
        else:
            beta = (Q(0), Q(0))
            check(b[1] == 0 and r < U*capital, row, "inactive cap")
            if j in holds:
                margin = h[0]-norm(d)
                declared = amount(case["margin"][name], row)
                check(l == r == c[j] > 0 and margin > 0 and
                      0 < declared <= h[1]-max(0, d[0], -d[1]), row, "strict hold")
            elif j in zeros:
                zero = (-h[1] if c[j] else h[0])-d[1]
                upper = (-h[0] if c[j] else h[1])-d[0]
                check(l == r == 0 and zero > 0 and
                      0 < amount(case["zero_slack"][name], row) <= upper, row, "zero slack")
            else:
                check(l > c[j] and overlaps(d, h), row, "interior purchase")
        info[name] = dict(face=f[j], bounds=[l, r], current=c[j], beta=beta,
                          gradient=g[j], hold_margin=margin, zero_slack=zero)
    for j, name in enumerate(outside, 16):
        info[name] = dict(face="exit", bounds=[0, 0], current=current[j])
    stats.update(capital=capital, turnover=turnover, exit_turnover=exits,
                 fee=FEE*turnover, q=q, h=h, total_multiplier=lam, positions=info)
    return stats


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
