"""Круговые блоки одной пары в одном году. Знаки и порядок до логарифма"""

from bisect import bisect_right
from dataclasses import dataclass
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from functools import cache
from itertools import accumulate
from math import prod


PREC = 96
TARGET = Q(201, 200)


@cache
def bp(ratio):
    if ratio <= 0:
        raise ValueError("nonpositive ratio")
    with localcontext() as ctx:
        ctx.prec = PREC
        return 10_000 * (Q(D(ratio.numerator).ln()) - Q(D(ratio.denominator).ln()))


DELTA = bp(TARGET)/12


def fmt(value):
    return format(Q(value), ".18f")


def sign(value):
    return "+" if value > 0 else "-" if value < 0 else "0"


def block_products(ratios, length):
    if len(ratios) != 12 or length not in (3, 6, 12):
        raise ValueError("circular calendar")
    return [prod(ratios[(i+j) % 12] for j in range(length)) for i in range(12)]


def starts_text(seq):
    return " ".join(str(i+1) for i in seq) if seq is not None else ""


@dataclass
class Mass:
    exact: int = 0
    mc: int = 0
    example: tuple = ()
    simulated: tuple | None = None


def distribution(products, patterns):
    """Произведения определяют и порядок, и совпадения независимо от точности логарифма"""
    histogram = {}
    for pick, exact, mc, witness in patterns:
        p = prod(products[i] for i in pick)
        mass = histogram.setdefault(p, Mass(example=pick))
        mass.exact += exact
        mass.mc += mc
        if witness is not None and mass.simulated is None:
            mass.simulated = witness
    return sorted(histogram.items())


@dataclass(frozen=True)
class Endpoint:
    left: Q
    right: Q
    alpha: Q

    @property
    def mean(self):
        return ((1-self.alpha)*bp(self.left) + self.alpha*bp(self.right))/12

    def compare(self, boundary):
        # Линейная интерполяция логарифмов эквивалентна сравнению целых степеней
        if self.left == self.right or not self.alpha:
            return self.left - boundary
        k, n = self.alpha.as_integer_ratio()
        return self.left**(n-k)*self.right**k - boundary**n


def percentile(atoms, method, probability):
    if method not in ("mc", "exact"):
        raise ValueError("weights")
    cumulative = list(accumulate(getattr(m, method) for _, m in atoms))
    x = probability*(cumulative[-1]-1)
    lo = int(x)
    hi = lo + int(x != lo)
    left, first = atoms[bisect_right(cumulative, lo)]
    right, second = atoms[bisect_right(cumulative, hi)]
    p = Endpoint(left, right, x-lo)
    name = "example" if method == "exact" else "simulated"
    info = dict(rank0=lo, rank1=hi, alpha_q=str(x-lo),
                value0_bp=fmt(bp(left)/12), value1_bp=fmt(bp(right)/12),
                starts0=starts_text(getattr(first, name)), starts1=starts_text(getattr(second, name)),
                percentile_bp=fmt(p.mean))
    return p, info


def effect(year_ratio, low, high):
    if year_ratio >= TARGET and low.compare(Q(1)) > 0:
        return "POSITIVE"
    if year_ratio <= 1/TARGET and high.compare(Q(1)) < 0:
        return "CONTROL"
    if low.compare(1/TARGET) > 0 and high.compare(TARGET) < 0:
        return "EQUIVALENT"
    return "UNCERTAIN"


def intervals(key, ratios, length, patterns):
    """Два распределения на общей точной опоре со своими кратностями"""
    products = block_products(ratios, length)
    atoms = distribution(products, patterns)
    total = prod(ratios)
    mean = bp(total)/12
    base = dict(**key, block=length)
    result = dict(**base, mean_bp=fmt(mean), delta_bp=fmt(DELTA),
                  ordered_sets=sum(m.exact for _,m in atoms), exact_distinct=len(atoms),
                  draws=sum(m.mc for _,m in atoms), mc_distinct=sum(m.mc>0 for _,m in atoms))
    if result["ordered_sets"] != 12**(12//length) or result["draws"] != 10_000:
        raise ValueError("multiplicities")
    witnesses, support = [], []
    for i, (p, m) in enumerate(atoms):
        support.append(dict(**base, index=i, product_q=str(p), mean_bp=fmt(bp(p)/12),
                            exact_count=m.exact, mc_count=m.mc, starts=starts_text(m.example)))
    edges = {}
    for method in ("mc", "exact"):
        left, a = percentile(atoms, method, Q(1,40))
        right, b = percentile(atoms, method, Q(39,40))
        witnesses.extend((dict(**base, method=method, tail="low", **a),
                          dict(**base, method=method, tail="high", **b)))
        for tail, x in (("low",left.mean), ("high",right.mean)):
            edges[method, tail] = x
            result[f"{method}_{tail}_bp"] = fmt(x)
        result[method+"_width_bp"] = fmt(right.mean-left.mean)
        result[method+"_case"] = "DEGENERATE" if length == 12 else effect(total, left, right)
        result[method+"_low_plus_delta_bp"] = fmt(left.mean+DELTA)
        result[method+"_high_minus_delta_bp"] = fmt(right.mean-DELTA)
    for tail in ("low","high"):
        result["mc_minus_exact_"+tail+"_bp"] = fmt(edges["mc",tail]-edges["exact",tail])
    result["case_differs"] = int(result["mc_case"] != result["exact_case"])
    return result, support, witnesses


def sqrt_value(q):
    with localcontext() as ctx:
        ctx.prec = PREC
        return Q((D(q.numerator)/D(q.denominator)).sqrt())


def halves(key, ratios):
    products = block_products(ratios, 6)
    annual = prod(ratios)
    sums = [bp(p) for p in products]
    center = bp(annual)/2
    rows = []
    for i, p in enumerate(products):
        j = (i+6) % 12
        if p*products[j] != annual:
            raise ValueError("opposite starts")
        rows.append(dict(**key, start_month=i+1, opposite_month=j+1, block_ratio_q=str(p),
                         sum_bp=fmt(sums[i]), opposite_sum_bp=fmt(sums[j]),
                         centered_sum_bp=fmt(sums[i]-center), repeated_mean_bp=fmt(sums[i]/6)))
    variance = sum((v-center)**2 for v in sums)/(12*72)
    extreme = dict(**key, min_starts=starts_text(i for i,p in enumerate(products) if p == min(products)),
                   max_starts=starts_text(i for i,p in enumerate(products) if p == max(products)),
                   min_mean_bp=fmt(min(sums)/6), max_mean_bp=fmt(max(sums)/6),
                   variance_bp2=fmt(variance), sigma_bp=fmt(sqrt_value(variance)))
    return rows, extreme
