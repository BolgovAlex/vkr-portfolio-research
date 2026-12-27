"""Парные месячные логарифмы и распределения на конечной круговой выборке"""

from bisect import bisect_left
from collections import Counter
from decimal import Context, Decimal
from fractions import Fraction as Q
from itertools import accumulate, product
from math import ceil, gcd, prod
from typing import NamedTuple

TARGET = Q(201, 200)
TAILS = (Q(1, 40), Q(39, 40))


def bp(ratio, periods=1):
    """10 000 ln(ratio) / periods с проверкой печати по внешним границам"""
    ctx = Context(prec=65)

    def enclose(value):
        if value == 1:
            return Q(0), Q(0)
        x = ctx.ln(Decimal(value))
        return Q(ctx.next_minus(x)), Q(ctx.next_plus(x))

    a, b = enclose(ratio.numerator), enclose(ratio.denominator)
    lo = (a[0] - b[1]) * 10_000 / periods
    hi = (a[1] - b[0]) * 10_000 / periods
    result = format((lo + hi) / 2, ".15f")
    if max(abs(Q(result) - v) for v in (lo, hi)) > Q(1, 10**15):
        raise ArithmeticError("LOG_ERROR_BP")
    return result


def compare(x, y):
    return int(x > y) - int(x < y)


def to_target(ratio, periods):
    """Знак разности среднего и ln(201/200)/12 без округления логарифмов"""
    g = gcd(12, periods)
    return compare(ratio ** (12 // g), TARGET ** (periods // g))


def counts(n, block, starts):
    """Кратности периодов, включая переход по кругу и обрезку последнего блока"""
    if not 1 <= block <= n or len(starts) != ceil(Q(n, block)):
        raise ValueError("BLOCK_LENGTH")
    freq = [0] * n
    for i, start in enumerate(starts):
        if type(start) is not int or not 0 <= start < n:
            raise ValueError("START_INDEX")
        for j in range(min(block, n - i * block)):
            freq[(start + j) % n] += 1
    return tuple(freq)


def design(n, block, draws):
    """Общая для всех пар кратность каждого состава в полном и заданном списках"""
    if not 1 <= block <= n or not draws:
        raise ValueError("BLOCK_OR_DRAWS")
    k = ceil(Q(n, block))
    exact = Counter(counts(n, block, s) for s in product(range(n), repeat=k))
    sample = Counter(counts(n, block, s) for s in draws)
    if sum(exact.values()) != n**k or not sample.keys() <= exact.keys():
        raise ArithmeticError("SUPPORT")
    if any(sum(w * f[i] for f, w in exact.items()) != n**k for i in range(n)):
        raise ArithmeticError("CIRCULAR_BALANCE")
    return {f: (w, sample[f]) for f, w in exact.items()}


class Atom(NamedTuple):
    ratio: Q
    vectors: int
    draws: int
    witness: tuple


def distribution(ratios, plan):
    """Склеиваем только равные произведения, даже если наборы месяцев различаются"""
    if not ratios or min(ratios) <= 0:
        raise ValueError("NONPOSITIVE_RATIO")
    atoms = {}
    for freq, (count, draws) in plan.items():
        value = prod((r**m for r, m in zip(ratios, freq, strict=True) if m), start=Q(1))
        if value in atoms:
            old = atoms[value]
            count += old.vectors
            draws += old.draws
            freq = old.witness
        atoms[value] = Atom(value, count, draws, freq)
    return [atoms[r] for r in sorted(atoms)]


def degenerate(ratios, block):
    n = len(ratios)
    return all(ratios[i] == ratios[(i + block) % n] for i in range(n))


def check_symmetry(atoms, total):
    """Два взаимно дополнительных по длине блока дают отражение вокруг среднего"""
    for left, right in zip(atoms, reversed(atoms)):
        if left.ratio * right.ratio != total**2 or left.vectors != right.vectors:
            raise ArithmeticError("TWO_BLOCK_SYMMETRY")


class Quantile(NamedTuple):
    ratio: Q
    periods: int
    first: int
    last: int
    fraction: Q
    first_atom: int
    last_atom: int

    def audit(self) -> dict:
        return dict(first_rank=self.first, last_rank=self.last, last_share=str(self.fraction),
                    first_atom=self.first_atom, last_atom=self.last_atom,
                    value_bp=bp(self.ratio, self.periods), vs_zero=compare(self.ratio, 1),
                    vs_delta=to_target(self.ratio, self.periods),
                    vs_minus_delta=-to_target(1 / self.ratio, self.periods))


def quantile(atoms, n, p, method):
    """Ранги с единицы, для линейной интерполяции усредняются логарифмы"""
    if method not in ("sim", "exact", "linear") or not 0 < p < 1:
        raise ValueError("QUANTILE_METHOD_OR_LEVEL")
    cumulative = list(accumulate(a.draws if method == "sim" else a.vectors for a in atoms))
    size = cumulative[-1]
    rank = Q(ceil(p * size)) if method == "exact" else 1 + p * (size - 1)
    left, right = int(rank), ceil(rank)
    i, j = bisect_left(cumulative, left), bisect_left(cumulative, right)
    share = rank - left
    num, den = share.numerator, share.denominator
    if i == j:
        value, den = atoms[i].ratio, 1
    else:
        value = atoms[i].ratio ** (den - num) * atoms[j].ratio ** num
    return Quantile(value, n * den, left, right, share, i + 1, j + 1)


def masses(atoms, n):
    """Доли по обеим мерам на одной и той же упорядоченной опоре"""
    vectors = sum(a.vectors for a in atoms)
    draws = sum(a.draws for a in atoms)
    signs = [to_target(a.ratio, n) for a in atoms]
    result = {}
    for test, mask in (("le_zero", [a.ratio <= 1 for a in atoms]),
                       ("ge_delta", [s >= 0 for s in signs])):
        selected = [a for a, yes in zip(atoms, mask) if yes]
        result["exact_p_" + test] = str(Q(sum(a.vectors for a in selected), vectors))
        result["sim_p_" + test] = str(Q(sum(a.draws for a in selected), draws))
    return result


def judgment(total, n, low, high):
    """Только компонент по росту, без заключения о прочих ограничениях S01"""
    if to_target(total, n) >= 0 and low["vs_zero"] > 0:
        return "POSITIVE"
    if to_target(1 / total, n) >= 0 and high["vs_zero"] < 0:
        return "NEGATIVE"
    if low["vs_minus_delta"] > 0 and high["vs_delta"] < 0:
        return "EQUIVALENT"
    return "UNRESOLVED"
