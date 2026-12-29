"""Учебный сертификат R103. Только заданный кандидат и точная арифметика"""

from fractions import Fraction as Q
from itertools import product
from typing import TypedDict

UNIT = (10_000_000, 20_000_000)
CAP = Q(1, 10)
FEE = Q(3, 10_000)
RETURNS = {"U": (Q(1, 50), Q(1, 25)), "N": (-Q(1, 50), Q(1, 50)),
           "D": (-Q(1, 25), -Q(1, 50))}


class Certificate(TypedDict):
    u: tuple[Q, ...]
    x: tuple[Q, ...]
    left: tuple[Q, ...]
    right: tuple[Q, ...]
    valid: bool


def _validate(nav, old, codes):
    if nav is None or old is None or codes is None:
        raise ValueError("UNKNOWN required argument")
    if type(old) is not tuple or len(old) != 2:
        raise ValueError("STOP old shape")
    if any(n is None for n in old):
        raise ValueError("UNKNOWN quantity")
    if type(nav) is not int or nav <= 0 or any(type(n) is not int or n < 0 for n in old):
        raise ValueError("STOP integer or sign")
    if sum(n * p for n, p in zip(old, UNIT)) > nav:
        raise ValueError("STOP shares exceed NAV")
    if type(codes) is not str or len(codes) != 2 or any(c not in RETURNS for c in codes):
        raise ValueError("STOP scenario codes")


def factors(u, x, codes, fee):
    """Четыре множителя капитала для заданных долей до округления"""
    cost = fee * sum(abs(a - b) for a, b in zip(x, u))
    for r, s in product(*(RETURNS[c] for c in codes)):
        yield (r, s), 1 - cost + r * x[0] + s * x[1]


def certificate(nav, old, codes, *, fee=FEE) -> Certificate:
    """Односторонние производные по росту каждой доли, включая угол в старой позиции"""
    _validate(nav, old, codes)
    if type(fee) not in (int, Q) or not 0 <= fee < Q(1, 50):
        raise ValueError("STOP certificate fee")
    u = tuple(Q(n * p, nav) for n, p in zip(old, UNIT))
    x = tuple({"U": CAP, "D": Q(0), "N": min(v, CAP)}[c] for c, v in zip(codes, u))
    scenarios = tuple(factors(u, x, codes, fee))
    if min(w for _, w in scenarios) <= 0 or sum(x) > Q(4, 5):
        raise ValueError("STOP infeasible candidate")
    scale = sum(1 / w for _, w in scenarios) / 4
    left, right = [], []
    for i, v in enumerate(x):
        slope = sum(r[i] / w for r, w in scenarios) / 4
        left.append(slope + (fee if v <= u[i] else -fee) * scale)
        right.append(slope + (fee if v < u[i] else -fee) * scale)
    valid = all((v == 0 or left[i] >= 0) and (v == CAP or right[i] <= 0)
                for i, v in enumerate(x))
    return Certificate(u=u, x=x, left=tuple(left), right=tuple(right), valid=valid)


def target(nav, old, codes):
    """Для двух учебных бумаг возвращает количества по отметкам 1000 и 2000 центов"""
    proof = certificate(nav, old, codes)
    if not proof["valid"]:
        raise ValueError("STOP no Kelly certificate")
    return tuple(n if x == u else (nav * x) // p
                 for n, p, u, x in zip(old, UNIT, proof["u"], proof["x"]))
