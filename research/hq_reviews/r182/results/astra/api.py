"""Агрегатные границы полезного дополнения P для одной книги и общей нормы"""

from fractions import Fraction as Q
from math import ceil, floor

from r182 import feed


MODES = ("best", "price_only")
GROUPS = ("HBM", "HBME")


def _number(value, rounding=round):
    """Фиксированная точность с направленным округлением концов"""
    if value is None:
        return None
    scale = 10**8
    whole, part = divmod(rounding(value * scale), scale)
    return f"{whole}.{part:08d}"


def _display(target, estimates, info):
    result: dict = dict(target=target, **info, bounds={})
    for key, (center, low, high) in estimates.items():
        result[key] = _number(center)
        result["bounds"][key] = dict(low=_number(low, floor), high=_number(high, ceil))
    return result


def _masses(b):
    # Нулевой счетчик доказывает нулевую массу, обратное после округления неверно
    n = b.scopes["ALL"].counts
    counts = dict(C=n["transferred"], U=n["transfer_unknown"] + n["censored"],
                  P=n["missing"], Z=n["zero"], R=n["positive"])
    out = {}
    for key, count in counts.items():
        v = Q(b.parts[key])
        feed.require(0 <= v <= 100 and (count > 0 or v == 0), "Несовместимая статья")
        error = Q(feed.PP) if count else Q(0)
        out[key] = v, max(Q(0), v - error), min(Q(100), v + error)
    feed.require(sum(x[1] for x in out.values()) <= 100 <= sum(x[2] for x in out.values()),
                 "Баланс назначений")
    return out


def _total(masses, keys):
    # Суммируем допуски и пересекаем с дополнением до 100 по остальным статьям
    center = sum(masses[k][0] for k in keys)
    other = masses.keys() - set(keys)
    low = max(sum(masses[k][1] for k in keys), 100 - sum(masses[k][2] for k in other))
    high = min(sum(masses[k][2] for k in keys), 100 - sum(masses[k][1] for k in other))
    return center, low, high


def _need(t, base):
    center, low, high = base
    return tuple(max(Q(0), t - v) for v in (center, high, low))


def _required(need, price):
    """Границы доли на положительном P, без отсечения на уровне 100%"""
    d, d_low, d_high = need
    p, p_low, p_high = price
    if not p_high:
        return None, None, None
    return (100 * d / p if p else None,
            100 * d_low / p_high,
            100 * d_high / p_low if p_low else (None if d_high else Q(0)))


def _status(t, current, ceiling):
    if t <= current[1]:
        return "ALREADY"
    if t > ceiling[2]:
        return "IMPOSSIBLE"
    if current[2] < t <= ceiling[1]:
        return "POSSIBLE"
    return "UNCERTAIN"


def _solve(masses, t):
    current = _total(masses, "C")
    price = _total(masses, "P")
    best_base = _total(masses, "CU")
    best_cap = _total(masses, "CUP")
    price_cap = _total(masses, "CP")
    gap = _need(t, current)
    best_need = _need(t, best_base)
    estimates = dict(
        gap_pp=gap,
        best_need_pp=best_need,
        best_pct=_required(best_need, price),
        price_only_pct=_required(gap, price),
        ceiling_pct=best_cap,
        price_only_ceiling_pct=price_cap,
        need_u_pp=_need(t, price_cap),
    )
    info = dict(best_status=_status(t, current, best_cap),
                price_only_status=_status(t, current, price_cap))
    if not price[1]:
        info["denominator_note"] = (
            "P_ZERO" if not price[2] else "P_MAY_APPROACH_ZERO"
        )
    return estimates, info


def frontier(b, t) -> dict:
    """Проценты покрытия от назначений и требуемые проценты от статьи P"""
    feed.require(type(t) is int and t in feed.LEVELS, "Уровень покрытия")
    return _display(t, *_solve(_masses(b), t))


def _group(books, group, t):
    estimates, info = {}, {}
    for mode in MODES:
        key = mode + "_pct"
        status = mode + "_status"
        states = {books[k][1][status] for k in group}
        info[status] = next(s for s in ("IMPOSSIBLE", "UNCERTAIN", "POSSIBLE", "ALREADY")
                            if s in states)
        values = {}
        for k in group:
            data, flags = books[k]
            if flags.get("denominator_note") == "P_ZERO" and flags[status] in ("ALREADY", "POSSIBLE"):
                # Такая книга не накладывает требования на общий коэффициент
                continue
            values[k] = data[key]
        if any(None in v for v in values.values()):
            estimates[key] = (None, None, None)
            info[mode + "_binding"] = None
            info[mode + "_reason"] = "NO_FINITE_GROUP_RATE_OR_UNCERTAIN_P"
        else:
            estimates[key] = (
                tuple(max(col) for col in zip(*values.values(), strict=True))
                if values else (0,) * 3
            )
            low = estimates[key][1]
            info[mode + "_binding"] = [k for k, v in values.items() if v[2] >= low]
    return _display(t, estimates, info)


def study() -> dict:
    books = {b.key: _masses(b) for b in feed.cases()}
    results = {k: {} for k in books}
    groups = {g: {} for g in GROUPS}
    for t in feed.LEVELS:
        raw = {k: _solve(masses, t) for k, masses in books.items()}
        for k, item in raw.items():
            results[k][str(t)] = _display(t, *item)
        for g in GROUPS:
            groups[g][str(t)] = _group(raw, g, t)
    return dict(books=results, groups=groups)
