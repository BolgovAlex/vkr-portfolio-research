"""Логарифмические вклады и все окна одной пары"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
from math import gcd, prod


def ratio(r):
    return f"{r.numerator}/{r.denominator}"


def bp(r):
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 50, ROUND_HALF_EVEN
        x = Decimal(r.numerator) / Decimal(r.denominator)
        return format((x.ln()*10000).quantize(Decimal("0.000001")), "f")


def sign(r):
    return (r > 1) - (r < 1)


def factors(w):
    return {t: w[t]/w[t-1] for t in range(1, len(w))}


def contributions(pair, days, w, executions):
    f = factors(w)
    daily = [dict(pair=pair, step=t, start=days[t-1], end=days[t], execution=int(t in executions),
                  ratio=ratio(r), gap_bp=bp(r)) for t, r in f.items()]
    groups = {"WHOLE": list(f), "JAN": list(range(1, 22)), "FEB": list(range(22, 41)),
              "EXEC_1": executions[:1], "EXEC_2": executions[1:], "BOTH_EXEC": executions,
              "OTHER": [t for t in f if t not in executions]}
    rows = []
    for group, steps in groups.items():
        r = prod((f[t] for t in steps), start=F(1))
        rows.append(dict(pair=pair, part=group, first_end=days[steps[0]], last_end=days[steps[-1]],
                         length=len(steps), ratio=ratio(r), gap_bp=bp(r)))
    return daily, rows


def windows(pair, days, w):
    n = len(w) - 1
    rows = []
    threshold = 1
    for length in range(1, n+1):
        outcomes = [w[a+length] / w[a] for a in range(n-length+1)]
        signs = [sign(r) for r in outcomes]
        if any(s != sign(w[-1]) for s in signs):
            threshold = length + 1
        row: dict = dict(pair=pair, length=length, positive=signs.count(1),
                         negative=signs.count(-1), equal=signs.count(0))
        for label, pick in (("worst", min), ("best", max)):
            r = pick(outcomes)
            a = outcomes.index(r)
            row.update({label+"_ratio": ratio(r), label+"_bp": bp(r),
                        label+"_start": days[a], label+"_end": days[a+length]})
        rows.append(row)
    for row in rows:
        row["stable_from"] = threshold
    return rows


def divisors(pair, days, w):
    """Каждая строка доказывает равенство двух соседних индикаторов сохранения"""
    remaining = {t: w[t] for t in range(1, len(w))}
    proof = []
    while remaining:
        total = prod(r.numerator * r.denominator for r in remaining.values())
        eliminated = []
        for t, r in remaining.items():
            others = total // (r.numerator * r.denominator)
            for side, d in (("NUM", r.numerator), ("DEN", r.denominator)):
                while (g := gcd(others, d)) > 1:
                    d //= g
                if d > 1:
                    proof.append(dict(pair=pair, step=t, date=days[t], level_ratio=ratio(r),
                                      side=side, divisor=d))
                    eliminated.append(t)
                    break
        if not eliminated:
            break
        for t in eliminated:
            del remaining[t]
    return proof, sorted(remaining)
