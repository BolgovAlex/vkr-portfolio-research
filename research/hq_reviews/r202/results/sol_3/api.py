"""Пороги полной потери для остатка заявки"""

from collections import Counter
from fractions import Fraction

from r202 import feed


INF = "INF"


def _int(c, key):
    value = c.get(key)
    feed.require(value is not None, "нет поля снимка", feed.UNKNOWN)
    feed.require(type(value) is int, "целое поле снимка")
    return value


def _bounds(c):
    feed.require(c is not None, "нет снимка", feed.UNKNOWN)
    feed.require(type(c) is dict, "формат снимка")
    size, mid2, side = (_int(c, key) for key in ("shares", "mid2", "d"))
    q0, lo, visible_hi, hi = (_int(c, key) for key in ("q0", "lo", "visible_hi", "hi"))
    feed.require(
        size > 0 and mid2 > 0 and side in (-1, 1) and 0 <= q0 <= lo <= visible_hi <= hi <= size,
        "размер, цена, сторона или границы",
    )
    feed.require(c.get("side") in (None, "BUY" if side == 1 else "SELL"), "смешение сторон")
    feed.require(_int(c, "p0") > 0 and _int(c, "cap") >= 0 and _int(c, "g0") >= 0, "цена или сумма")
    feed.require(c.get("blocks") is not None, "нет блоков", feed.UNKNOWN)
    per_share_budget = Fraction(feed.BUDGET * mid2, 2 * feed.DEN)
    budget = size * per_share_budget
    sure = possible = None
    for q in range(lo, hi + 1):
        gross_lo, gross_hi = feed.sections(c, q)
        worst, best = (gross_hi, gross_lo) if side == 1 else (gross_lo, gross_hi)
        cost_worst = feed.cost(c, q, worst, mid2)
        feed.require(cost_worst <= q * per_share_budget, "исполнение вне бюджета защитной цены")
        if q == size:
            full = (None, q, gross_lo)
            return (sure if sure is not None else full), full

        cost_best = feed.cost(c, q, best, mid2) if best != worst else cost_worst
        remaining = size - q
        lower = (budget - cost_worst) / remaining
        upper = (budget - cost_best) / remaining
        if sure is None or lower < sure[0]:
            sure = lower, q, worst
        if possible is None or upper > possible[0]:
            possible = upper, q, best
    return sure, possible


def _describe(c, bound):
    limit, q, gross = bound
    remaining = c["shares"] - q
    witness = {
        "q": q,
        "gross": gross,
        "unfilled": remaining,
        "loss_bp_per_cent": str(Fraction(2 * feed.DEN * remaining, c["shares"] * c["mid2"])),
    }
    if limit is None:
        return INF, dict(witness, last_half_cent=INF, first_over_half_cent=None, first_over_mid2=None)

    last2 = (2 * limit) // 1
    first_over_mid2 = c["mid2"] + c["d"] * (last2 + 1)
    return str(limit), dict(
        witness,
        last_half_cent=str(Fraction(last2, 2)),
        first_over_half_cent=str(Fraction(last2 + 1, 2)),
        first_over_mid2=first_over_mid2 if first_over_mid2 > 0 else None,
    )


def threshold(c):
    """Пороги в центах подписанного движения от сигнальной середины"""
    try:
        sure, possible = _bounds(c)
    except KeyError:
        return _unknown("неполный агрегат")
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != feed.UNKNOWN:
            raise
        return _unknown(reason)

    sure_limit, sure_at = _describe(c, sure)
    possible_limit, possible_at = _describe(c, possible)
    return {
        "status": feed.PASS,
        "sure_through": sure_limit,
        "possible_through": possible_limit,
        "sure_at": sure_at,
        "possible_at": possible_at,
    }


def _unknown(reason):
    return {
        "status": feed.UNKNOWN,
        "reason": reason,
        "sure_through": None,
        "possible_through": None,
        "sure_at": None,
        "possible_at": None,
    }


def _status(result, move):
    sure = result["sure_through"]
    possible = result["possible_through"]
    if sure is None:
        return feed.UNKNOWN
    if sure == INF or move <= Fraction(sure):
        return feed.PASS
    if possible != INF and move > Fraction(possible):
        return feed.FAIL
    return feed.UNKNOWN


def _count(rows):
    paired = [row for row in rows if row["panel"] == "PAIRED"]
    return {
        "cases": len(rows),
        "paired": len(paired),
        "no_mark": len(rows) - len(paired),
        "status": dict(Counter(row["status"] for row in paired)),
        "sure_infinite": sum(row["sure_through"] == INF for row in rows),
        "possible_infinite": sum(row["possible_through"] == INF for row in rows),
    }


def study():
    records = list(feed.cases())
    cases = {c["id"]: threshold(c) for c in records}
    marks = feed.marks()
    feed.require(set(marks) == {c["signal_id"] for c in records}, "сигналы будущей оценки")

    groups = {name: {} for name in ("shares", "delay_ms", "side")}
    binding = Counter()
    for c in records:
        row = cases[c["id"]]
        witness = row["sure_at"]
        if witness is not None:
            q = witness["q"]
            if q == c["shares"]:
                binding["full_fill"] += 1
            elif q == 0:
                binding["zero_fill"] += 1
            elif q == c["lo"]:
                binding["min_fill"] += 1
            else:
                binding["above_min_fill"] += 1

        next_mid2 = marks[c["signal_id"]]
        if next_mid2 is None:
            row.update(panel="NO_MARK", move_cents=None, status=None)
        else:
            feed.require(type(next_mid2) is int and next_mid2 > 0, "будущая отметка")
            move = Fraction(c["d"] * (next_mid2 - c["mid2"]), 2)
            row.update(panel="PAIRED", move_cents=str(move), status=_status(row, move))

        for name, group in groups.items():
            group.setdefault(str(c[name]), []).append(row)
    summary = {
        "overall": _count(cases.values()),
        "by_shares": {key: _count(rows) for key, rows in groups["shares"].items()},
        "by_delay_ms": {key: _count(rows) for key, rows in groups["delay_ms"].items()},
        "by_side": {key: _count(rows) for key, rows in groups["side"].items()},
        "sure_witness_fill": dict(binding),
    }
    return {"cases": cases, "summary": summary}
