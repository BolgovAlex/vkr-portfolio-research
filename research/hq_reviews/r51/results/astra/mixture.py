"""Рациональные скобки и общее разбиение вероятностей для обеих интерполяций"""

from dataclasses import dataclass
from fractions import Fraction as F
from functools import cmp_to_key

from scores import TARGETS, bp, sign
from source import BOOKS, FORECASTS, METHODS, N, PAIRS, check

Q = 10**72
STEPS = 80
GRID = 10**32


def ceil_ratio(n, d):
    return -(-n // d)


def series(a, b):
    """Включение Q ln(a/b) для 1 <= a/b <= 2 без вещественных операций"""
    check(b <= a <= 2*b, "range")
    z0 = Q*(a-b)//(a+b)
    z1 = ceil_ratio(Q*(a-b), a+b)
    p0, p1 = z0, z1
    lo = hi = 0
    for j in range(STEPS):
        lo += 2*p0//(2*j+1)
        hi += ceil_ratio(2*p1, 2*j+1)
        p0 = p0*z0*z0//Q**2
        p1 = ceil_ratio(p1*z1*z1, Q**2)
    power = 2*STEPS+1
    tail = ceil_ratio(18*Q, 8*power*3**power)
    return lo, hi+tail


LN2 = series(2, 1)


def log_bounds(x):
    check(x > 0, "positive")
    if x == 1:
        return (0, 0)
    a, b = x.numerator, x.denominator
    k = a.bit_length()-b.bit_length()
    if a << max(-k, 0) < b << max(k, 0):
        k -= 1
    lo, hi = series(a << max(-k, 0), b << max(k, 0))
    correction = sorted(k*r for r in LN2)
    return lo+correction[0], hi+correction[1]


def certified(h, b, u):
    """Знак линейной формы на рациональном свидетеле"""
    t, n = u.numerator, u.denominator
    lo, hi = [(n-t)*x + t*y for x, y in zip(h, b, strict=True)]
    if lo > 0:
        return 1
    if hi < 0:
        return -1
    check(lo == hi == 0, "неразрешенный знак")
    return 0


@dataclass(frozen=True)
class Cut:
    name: str
    left: F
    right: F


def bracket(name, h, b):
    # При разных знаках корень равен |h|/(|h|+|b|)
    a0, a1 = sorted(map(abs, h))
    b0, b1 = sorted(map(abs, b))
    left = F(GRID*a0//(a0+b1)-1, GRID)
    right = F(ceil_ratio(GRID*a1, a1+b0)+1, GRID)
    check(0 < left < right < 1 and right-left <= F(4, GRID), name)
    check(certified(h, b, left)*certified(h, b, right) == -1, name)
    return Cut(name, left, right)


def ranking(signs):
    def compare(i, j):
        if i == j:
            return 0
        if i+"-"+j in signs:
            return -signs[i+"-"+j]
        return signs[j+"-"+i]

    ordered = sorted(BOOKS, key=cmp_to_key(compare))
    result = ordered[0]
    for i, j in zip(ordered, ordered[1:]):
        result += ("=" if compare(i, j) == 0 else ">") + j
    return result


def examples(products):
    # Точные отношения для равных масс и доли 96% у границы B-M
    for method in METHODS:
        for u in (F(1, 2), F(24, 25)):
            p, q = u.numerator, u.denominator
            signs, values = {}, {}
            for key in TARGETS:
                h, b = (products[method, f, key] for f in FORECASTS)
                ratio = h**(q-p)*b**p
                signs[key] = sign(ratio)
                values[key.replace("-", "").lower()+"_bp"] = bp(ratio, N*q)
            yield dict(method=method, u=str(u), **values, ranking=ranking(signs))


def partition(products):
    bounds, roots, proof = {}, [], []
    for method in METHODS:
        for target in TARGETS:
            x, y = (products[method, f, target] for f in FORECASTS)
            h, b = log_bounds(x), log_bounds(y)
            check((certified(h, b, F(0)), certified(h, b, F(1))) == (sign(x), sign(y)), target)
            name = method+"_"+target.replace("-", "")
            bounds[method, target] = h, b, name
            root = None
            if sign(x)*sign(y) == -1:
                root = bracket(name, h, b)
                roots.append(root)
            zero = name if root else ("[0,1]" if x == y == 1 else
                                      "0" if x == 1 else "1" if y == 1 else "NONE")
            proof.append(dict(method=method, model=target if target in BOOKS else "",
                              pair=target if target in PAIRS else "", sign_history=sign(x),
                              sign_boosted_market=sign(y), zero=zero,
                              lower=str(root.left) if root else "", upper=str(root.right) if root else "",
                              log_scale=Q, h_lo=h[0], h_hi=h[1], b_lo=b[0], b_hi=b[1]))
    cuts = [Cut("0", F(0), F(0)), *sorted(roots, key=lambda x: x.left), Cut("1", F(1), F(1))]
    cells = []
    for i, c in enumerate(cuts):
        if i:
            prev = cuts[i-1]
            check(prev.right < c.left, "пересекающиеся скобки")
            u = (prev.right+c.left)/2
            cells.append((f"({prev.name},{c.name})", Cut("", u, u)))
        cells.append(("{"+c.name+"}", c))
    output = []
    for domain, sample in cells:
        for method in METHODS:
            signs = {}
            for key in TARGETS:
                h, b, name = bounds[method, key]
                if name == sample.name:
                    signs[key] = 0
                else:
                    side = certified(h, b, sample.left)
                    check(side == certified(h, b, sample.right), (name, domain))
                    signs[key] = side
            columns = {k.replace("-", "").lower()+"_sign": v for k, v in signs.items()}
            output.append(dict(method=method, domain=domain, witness=sample.name or str(sample.left),
                               **columns, ranking=ranking(signs)))
    return proof, output
