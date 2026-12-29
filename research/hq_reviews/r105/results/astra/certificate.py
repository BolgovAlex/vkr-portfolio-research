"""Точная проверка касательной к среднему логарифму в заданных сценариях R105"""

from fractions import Fraction as F
from itertools import product


FEE = F(3, 10_000)


def verify(condition, where):
    if not condition:
        raise ValueError(f"UNKNOWN Kelly proof/{where}")


def normalized():
    """Один и тот же набор исходов после деления на оставшуюся долю капитала"""
    table = []
    for signs in product((-1, 1), repeat=8):
        returns = tuple(F(105 + 2000 * s, 10_000) for s in signs)
        w = 1 + sum(returns) / 10
        verify(w > 0, "positive scenario")
        table.append((signs, returns, w))

    q = sum(1 / w for _, _, w in table) / 256
    slopes = [sum(r[i] / w for _, r, w in table) / 256 for i in range(8)]
    d = slopes[0]
    verify(len(set(slopes)) == 1 and q + F(4, 5) * d == 1, "symmetry")
    bound = FEE / (1 - F(4, 5) * FEE)
    verify(min(d, q / 50) > bound, "strict multipliers")
    return table, dict(q=q, d=d, min_W=min(w for _, _, w in table),
                       max_W=max(w for _, _, w in table),
                       correction_bound=bound, scaled_upper_margin=d - bound,
                       scaled_lower_margin=q / 50 - bound)


def check(table, constants, nav, old, marks, weights, step, state):
    """Пересчитать градиент непосредственно через G для конкретного состояния H"""
    keys = sorted(weights)
    u = {k: F(qty * marks[k] * 10_000, nav) for k, qty in old.items()}
    cost = FEE * sum(abs(weights.get(k, 0) - u.get(k, 0))
                     for k in sorted(set(old) | set(keys)))
    a = 1 - cost
    verify(len(keys) == 8 and all(10 * x == a > 0 for x in weights.values()), "caps")
    verify(sum(weights.values()) == F(4, 5) * a, "aggregate")
    z = {k: (weights[k] > u.get(k, 0)) - (weights[k] < u.get(k, 0)) for k in keys}
    trace = []
    inv = F(0)
    slopes = dict.fromkeys(keys, F(0))
    for signs, returns, w in table:
        g = a + sum(weights[k] * r for k, r in zip(keys, returns, strict=True))
        verify(g == a * w > 0, "G")
        inv += 1 / g
        for key, r in zip(keys, returns, strict=True):
            slopes[key] += r / g
        trace.append(dict(step=step, state=state, model="H",
                          signs="".join("+" if s > 0 else "-" for s in signs),
                          W=w, G=g, inverse_G=1 / g))
    q, d = constants["q"], constants["d"]
    big_q = inv / 256
    verify(big_q * a == q and all(v * a == 256 * d for v in slopes.values()), "scaling")
    b = 1 + FEE * sum(z.values()) / 10
    lam = {k: (d - FEE * z[k] / b) / a for k in keys}
    total = sum(lam.values())
    verify(a * b * (big_q + total / 10) == 1, "shadow cost")

    rows = []
    for key in keys:
        slope = slopes[key] / 256 - FEE * z[key] * big_q
        rhs = lam[key] + FEE * z[key] * total / 10
        verify(lam[key] > 0 and slope == rhs, "selected/" + key)
        rows.append(dict(step=step, state=state, model="H", A=a, key=key,
                         z=z[key], upper=lam[key], lower=0, aggregate=0,
                         gradient=slope, residual=slope - rhs))

    # Две допустимые ситуации для любой прочей свободной координаты с целью ноль
    for direction, kind in ((0, "OTHER_EMPTY"), (-1, "OTHER_HELD")):
        mu = (q / 50 + FEE * direction / b) / a
        slope = (-F(1, 50) - FEE * direction) * big_q
        rhs = FEE * direction * total / 10 - mu
        verify(mu > 0 and slope == rhs, "other/" + kind)
        rows.append(dict(step=step, state=state, model="H", A=a, key=kind,
                         z=direction, upper=0, lower=mu, aggregate=0,
                         gradient=slope, residual=slope - rhs))
    return trace, rows
