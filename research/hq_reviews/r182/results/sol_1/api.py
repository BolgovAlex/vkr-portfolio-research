"""Границы переноса назначений по входным фазам R182"""

from decimal import Decimal, localcontext
from fractions import Fraction as Q
from math import ceil, floor

from r182 import feed


PHASES = ("STRICT", "FLAT")
NOMINAL = "nominal_of_all_target_budget"
ZERO = (Q(0), Q(0))
UNIT = 10**6


def _intersect(*bands):
    low = max(b[0] for b in bands)
    high = min(b[1] for b in bands)
    feed.require(low <= high, "Несовместимый баланс агрегатов")
    return low, high


def _sum(*bands):
    return sum(b[0] for b in bands), sum(b[1] for b in bands)


def _subtract(left, right):
    return left[0] - right[1], left[1] - right[0]


def _divide(num, den):
    feed.require(den[0] > 0, "Не подтвержден положительный знаменатель")
    values = [x / y for x in num for y in den]
    return min(values), max(values)


def _product(left, right):
    values = [x * y for x in left for y in right]
    return min(values), max(values)


def _pct_band(value):
    value = Q(value)
    error = Q(feed.PP)
    return _intersect((value - error, value + error), (Q(0), Q(100)))


def _amounts(scopes, field):
    error = Q(feed.CENT)
    out = {}
    for key in feed.SCOPES:
        scope = scopes[key]
        mean = Q(scope.mean[field])
        out[key] = (scope.n * max(Q(0), mean - error), scope.n * (mean + error))
    out["ALL"] = _intersect(out["ALL"], _sum(*(out[g] for g in PHASES)))
    return out


def _weight_routes(assigned):
    direct = {g: _divide(assigned[g], assigned["ALL"]) for g in PHASES}
    grouped = {}
    for phase, other in (PHASES, PHASES[::-1]):
        lo, hi = assigned[phase]
        other_lo, other_hi = assigned[other]
        grouped[phase] = (lo / (lo + other_hi), hi / (hi + other_lo))
    strict = _intersect(
        direct["STRICT"],
        grouped["STRICT"],
        _subtract((1, 1), direct["FLAT"]),
        _subtract((1, 1), grouped["FLAT"]),
    )
    return {"STRICT": strict, "FLAT": _subtract((1, 1), strict)}, direct, grouped


def _phase_caps(scope, nominal):
    transferred = scope.counts["transferred"] > 0
    unverified = scope.counts["transfer_unknown"] + scope.counts["censored"] > 0
    if transferred and unverified:
        capacity = (Q(0), nominal[1])
        return capacity, capacity
    if transferred:
        return nominal, ZERO
    if unverified:
        return ZERO, nominal
    _intersect(nominal, ZERO)
    return ZERO, ZERO


def _fmt(value):
    with localcontext() as ctx:
        ctx.prec = 60
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.6f}"


def _outward(band, factor=1):
    low, high = band
    integers = floor(low * factor * UNIT), ceil(high * factor * UNIT)
    return [f"{Decimal(x).scaleb(-6):.6f}" for x in integers]


def _order(gap):
    if gap[0] > 0:
        return "HIGHER"
    if gap[1] < 0:
        return "LOWER"
    return "EQUAL" if gap == ZERO else "UNKNOWN"


def phases(b):
    """Вернуть денежное покрытие каждой фазы и ее вес в книге"""
    scopes = b.scopes
    feed.require(sum(scopes[g].n for g in PHASES) == scopes["ALL"].n, "Число входов")
    assigned = _amounts(scopes, "assigned")
    notionals = _amounts(scopes, "nominal")
    weights, direct, grouped = _weight_routes(assigned)
    local_nominal = {
        g: _intersect(
            _pct_band(scopes[g].pct[NOMINAL]),
            tuple(100 * v for v in _divide(notionals[g], assigned[g])),
        )
        for g in feed.SCOPES
    }
    # Номинал, C и U ниже выражены в процентах от назначений всей книги
    nominal_mass = {
        g: _intersect(
            _product(weights[g], local_nominal[g]),
            tuple(100 * v for v in _divide(notionals[g], assigned["ALL"])),
        )
        for g in PHASES
    }
    caps = {g: _phase_caps(scopes[g], nominal_mass[g]) for g in PHASES}
    c_all = _intersect(_pct_band(b.parts["C"]), _sum(*(caps[g][0] for g in PHASES)))
    u_all = _intersect(_pct_band(b.parts["U"]), _sum(*(caps[g][1] for g in PHASES)))
    other_parts = _sum(*(_pct_band(b.parts[key]) for key in "PZR"))
    nominal_all = _intersect(
        local_nominal["ALL"],
        _sum(*nominal_mass.values()),
        _sum(c_all, u_all),
        _subtract((100, 100), other_parts),
    )
    c_all = _intersect(c_all, _subtract(nominal_all, u_all))
    u_all = _intersect(u_all, _subtract(nominal_all, c_all))

    covered = {}
    unknown = {}
    for phase, other in (PHASES, PHASES[::-1]):
        c_cap, u_cap = caps[phase]
        unknown[phase] = _intersect(u_cap, _subtract(u_all, caps[other][1]))
        c_mass = _intersect(
            c_cap,
            _subtract(c_all, caps[other][0]),
            _subtract(nominal_mass[phase], unknown[phase]),
        )
        covered[phase] = _intersect(
            (Q(0), local_nominal[phase][1]),
            _divide(c_mass, weights[phase]),
            _subtract(local_nominal[phase], _divide(unknown[phase], weights[phase])),
        )

    strict, flat = PHASES
    # Разность с общим покрытием равна разности фаз, умноженной на вес другой фазы
    difference = _intersect(
        _subtract(covered[strict], covered[flat]),
        _divide(_subtract(covered[strict], c_all), weights[flat]),
        _divide(_subtract(c_all, covered[flat]), weights[strict]),
    )
    result = {}
    for phase, other in (PHASES, PHASES[::-1]):
        scope = scopes[phase]
        targets, transferred = (scope.counts[k] for k in ("targets", "transferred"))
        vs_other = difference if phase == strict else _subtract(ZERO, difference)
        vs_all = _intersect(
            _subtract(covered[phase], c_all), _product(vs_other, weights[other])
        )
        weight_low, weight_high = _outward(weights[phase], 100)
        c_low, c_high = _outward(covered[phase])
        own = scope.n * Q(scope.mean["assigned"])
        whole = scopes["ALL"].n * Q(scopes["ALL"].mean["assigned"])
        grouped_total = own + scopes[other].n * Q(scopes[other].mean["assigned"])
        result[phase] = {
            "n": scope.n,
            "weight_low_pct": weight_low,
            "weight_high_pct": weight_high,
            "weight_from_all_approx_pct": _fmt(100 * own / whole),
            "weight_from_sum_approx_pct": _fmt(100 * own / grouped_total),
            "weight_from_all_bounds_pct": _outward(direct[phase], 100),
            "weight_from_sum_bounds_pct": _outward(grouped[phase], 100),
            "c_low_pct": c_low,
            "c_high_pct": c_high,
            "nominal_pct": format(scope.pct[NOMINAL], "f"),
            "nominal_bounds_pct": _outward(local_nominal[phase]),
            "u_bounds_pct_of_all": _outward(unknown[phase]),
            "targets": targets,
            "transferred": transferred,
            "transferred_count_pct": _fmt(Q(100 * transferred, targets)) if targets else None,
            "count_pct_reason": None if targets else "no_targets",
            "difference_vs_all_pp": _outward(vs_all),
            "difference_vs_other_pp": _outward(vs_other),
            "versus_all": _order(vs_all),
            "versus_other": _order(vs_other),
        }
    return result


def study():
    return {"books": {book.key: phases(book) for book in feed.cases()}}
