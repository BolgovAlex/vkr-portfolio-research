"""Изолированные проверки заранее заданных учебных кандидатов, без переноса счета"""

from fractions import Fraction as Q
from itertools import product
from math import prod

from kelly import CAP, FEE, RETURNS, UNIT, certificate, factors, target

NAV = 100_000_000_000
A = Q(1, 50)
K = A ** 2 * CAP


def neutral_test(x, b, other, turnover, fee):
    """Точный числитель условия у левой стороны излома после спаривания исходов"""
    lo, hi = RETURNS[other]
    m = 1 - fee * turnover + b * (hi + lo) / 2
    s = b * (hi - lo) / 2
    return (fee * m - A ** 2 * x) * (m ** 2 - (A * x) ** 2) - (fee * m + A ** 2 * x) * s ** 2


def universal(fee):
    """Два наихудших края нейтрального столбца для комиссий от нуля до 3 б.п."""
    if not 0 <= fee <= FEE:
        raise ValueError("STOP fee outside proof")
    return (neutral_test(CAP, 0, "D", 1 - CAP, fee) >= 0
            and neutral_test(CAP, CAP, "N", 1 - 2 * CAP, fee) >= 0)


def cases():
    states = [(NAV, old) for old in ((0, 0), (1, 1), (500, 300), (750, 375),
                                      (999, 499), (1000, 500), (1001, 501),
                                      (1000, 4500), (10000, 0), (0, 5000))]
    states.extend((n, (0, 0)) for n in (99_999_999, 100_000_000, 199_999_999, 200_000_000))
    for nav, old in states:
        for i, j in product(RETURNS, repeat=2):
            pair = i + j
            p = certificate(nav, old, pair)
            q = target(nav, old, pair)
            yield dict(nav=nav, old_a=old[0], old_b=old[1], codes=pair,
                       x_a=p["x"][0], x_b=p["x"][1],
                       left_a=p["left"][0], right_a=p["right"][0],
                       left_b=p["left"][1], right_b=p["right"][1],
                       target_a=q[0], target_b=q[1], valid=int(p["valid"]))


def boundaries():
    # Только заранее заданные точки, десятичные концы проверяются рационально
    for other in ("D", "N", "U"):
        b = Q(0) if other == "D" else CAP
        lo, hi = RETURNS[other]
        m, s = 1 + b * (hi + lo) / 2, b * (hi - lo) / 2
        g = m ** 2 - (A * CAP) ** 2
        equality = K * (g + s ** 2) / (m * (g - s ** 2))
        for old_b in (int(NAV * b / UNIT[1]), 4500):
            old = (1000, old_b)
            pair = "N" + other
            for name, fee in (("low", Q(3, 100000)), ("simple", K), ("flat_equality", equality),
                              ("bracket_low", Q(400016, 10**10)), ("bracket_high", Q(400017, 10**10)),
                              ("contract", FEE)):
                proof = certificate(NAV, old, pair, fee=fee)
                u, x = proof["u"], proof["x"]
                turnover = abs(x[1] - u[1])
                condition = neutral_test(x[0], x[1], other, turnover, fee)
                lot = (x[0] - Q(UNIT[0], NAV), x[1])
                delta = (prod(w for _, w in factors(u, lot, pair, fee))
                         - prod(w for _, w in factors(u, x, pair, fee)))
                yield dict(codes=pair, old_a=1000, old_b=old_b, turnover=turnover,
                           case=name, fee=fee, bp=format(fee * 10000, ".10f"),
                           condition=condition, left_a=proof["left"][0],
                           valid=int(proof["valid"]), uniform=int(universal(fee)),
                           less_one_product_delta=delta, less_one_better=int(delta > 0))
