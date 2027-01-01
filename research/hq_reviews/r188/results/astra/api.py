"""Дневные вклады для двух книг R67, левая минус правая"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from typing import NamedTuple

from r188 import feed


KEYS = ("capital_usd", "weight_usd", "basket_usd", "unresolved_usd")
PHASES = ("START", "MODEL", "PLAN_CLOSE_3")
TOL = D("0.00000001")


class _Day(NamedTuple):
    previous: tuple
    current: tuple
    exact: tuple
    unknown: bool


def _check(ok):
    if not ok:
        raise ValueError("STOP несовместимые ряды R67")


def _number(x):
    return isinstance(x, D) and x.is_finite()


def _fmt(x):
    if isinstance(x, Q):
        x = D(x.numerator) / D(x.denominator)
    return format(x, "z.12f")


def _parts(v, u, e, f, p, q):
    """Два порядка применения разности произведений к левым и правым значениям"""
    w, z = e / v, f / u
    x, y = p / e, q / f
    avg_v, avg_w, avg_r = (v + u) / 2, (w + z) / 2, (x + y) / 2
    weight = avg_v * avg_r * (w - z)
    primary = (avg_w * avg_r * (v - u), weight, (e + f) * (x - y) / 2, 0)
    alternate = ((w * x + z * y) * (v - u) / 2, weight, avg_v * avg_w * (x - y), 0)
    return primary, alternate


def _inputs(previous, current):
    a, b = previous
    l, r = current
    return (a["nav_usd"], b["nav_usd"], a["equity_usd"], b["equity_usd"],
            l["price_change_usd"], r["price_change_usd"])


def _days(left, right):
    _check(len(left) == len(right) >= 2)
    books = (left[0]["book"], right[0]["book"])
    _check(books[0] != books[1] and set(books) <= set(feed.BOOKS["R67"]))
    days = []
    previous = None
    for i, current in enumerate(zip(left, right, strict=True)):
        l, r = current
        _check((l["book"], r["book"]) == books)
        _check(l["date"] == r["date"] and l["phase"] == r["phase"] in PHASES)
        _check(l.get("signal") == r.get("signal"))
        for row in current:
            _check(row.get("panel", "R67") == "R67")
            _check(_number(row["nav_usd"]) and row["nav_usd"] >= 0)
            e = row["equity_usd"]
            _check(e is None or (_number(e) and e >= 0))
        if previous is not None:
            _check(previous[0]["date"] < l["date"] and l["phase"] != "START")
            _check(PHASES.index(previous[0]["phase"]) <= PHASES.index(l["phase"]))
            for old, new in zip(previous, current, strict=True):
                p, earned, fee = (new[k] for k in ("price_change_usd", "earned_usd", "fee_usd"))
                _check(all(_number(x) for x in (p, earned, fee)) and fee >= 0)
                _check(new["nav_usd"] - old["nav_usd"] == p + earned - fee)

            values = _inputs(previous, current)
            v, u, e, f, p, q = values
            # Для строгих сравнений сохраняем также точные рациональные компоненты
            if v and u and e and f:
                exact = _parts(*map(Q, values))
                unknown = False
            else:
                cash_start = i == 1 and previous[0]["phase"] == "START" and e == f == p == q == 0
                unknown = not cash_start
                exact = ((Q(0), Q(0), Q(0), Q(p - q)),) * 2
            _check(all(sum(parts) == Q(p - q) for parts in exact))
            days.append(_Day(previous, current, exact, unknown))
        previous = current
    return days


def _gap(rows):
    return rows[0]["nav_usd"] - rows[1]["nav_usd"]


def _dominant(parts, change, unknown):
    if unknown:
        return None
    capital, weight, basket, _ = parts
    return abs(basket) > abs(capital) + abs(weight) and basket * Q(change) > 0


def _report(days):
    initial, final = days[0].previous, days[-1].current
    change = _gap(final) - _gap(initial)
    price = earned = fees = D(0)
    totals = [[D(0)] * 4 for _ in range(2)]
    exact = [[Q(0)] * 4 for _ in range(2)]
    for day in days:
        l, r = day.current
        values = _inputs(day.previous, day.current)
        v, u, e, f, p, q = values
        price += p - q
        earned += l["earned_usd"] - r["earned_usd"]
        fees += r["fee_usd"] - l["fee_usd"]
        parts = _parts(*values) if v and u and e and f else ((0, 0, 0, p - q),) * 2
        for j in (0, 1):
            for k, amount in enumerate(parts[j]):
                totals[j][k] += amount
                exact[j][k] += day.exact[j][k]

    _check(price + earned + fees == change)
    for j in (0, 1):
        _check(sum(exact[j]) == Q(price) and abs(sum(totals[j]) - price) <= TOL)
    unknown = sum(day.unknown for day in days)
    effect = [dict(zip(KEYS, map(_fmt, row), strict=True)) for row in totals]
    margins = [None if unknown else _fmt(abs(b) - abs(c) - abs(w)) for c, w, b, _ in exact]
    return {
        "pair": initial[0]["book"] + "-" + initial[1]["book"],
        "start": initial[0]["date"],
        "end": final[0]["date"],
        "transitions": len(days),
        "status": "UNKNOWN" if unknown else "OK",
        "unresolved_days": unknown,
        "initial_gap_usd": _fmt(_gap(initial)),
        "final_gap_usd": _fmt(_gap(final)),
        "effects": effect[0],
        "alternate": effect[1],
        "price_usd": _fmt(price),
        "earned_usd": _fmt(earned),
        "fee_effect_usd": _fmt(fees),
        "change_usd": _fmt(change),
        "dominant": _dominant(exact[0], change, unknown),
        "alternate_dominant": _dominant(exact[1], change, unknown),
        "capital_shift_usd": _fmt(exact[1][0] - exact[0][0]),
        "margin_usd": margins[0],
        "alternate_margin_usd": margins[1],
    }


def split(left, right):
    """Первая дата задает остатки, движения идут со второй строки"""
    with localcontext() as ctx:
        ctx.prec = 70
        try:
            return _report(_days(left, right))
        except (KeyError, TypeError, IndexError, ArithmeticError):
            raise ValueError("STOP входы R67") from None


def _example(day):
    _, _, e, f, p, q = _inputs(day.previous, day.current)
    return {
        "date": day.current[0]["date"],
        "phase": day.current[0]["phase"],
        "left": {"equity_usd": _fmt(e), "price_usd": _fmt(p), "per_dollar": _fmt(p / e)},
        "right": {"equity_usd": _fmt(f), "price_usd": _fmt(q), "per_dollar": _fmt(q / f)},
        "effects": dict(zip(KEYS, map(_fmt, day.exact[0]), strict=True)),
        "alternate_basket_usd": _fmt(day.exact[1][2]),
    }


def _detail(days):
    report = _report(days)
    known = [d for d in days if not d.unknown and d.previous[0]["equity_usd"]
             and d.previous[1]["equity_usd"]]
    report["basket_extremes"] = {}
    for key, sign in (("positive", 1), ("negative", -1)):
        best = max(known, key=lambda d: sign * d.exact[0][2], default=None)
        report["basket_extremes"][key] = (
            _example(best) if best and sign * best.exact[0][2] > 0 else None
        )
    report["daily_opposite_signs"] = {
        key: sum(d.exact[0][i] * d.exact[1][i] < 0 for d in known)
        for i, key in enumerate(KEYS[:3])
    }
    return report


def study():
    paths = feed.paths("R67")
    result = {}
    with localcontext() as ctx:
        ctx.prec = 70
        for a, b in feed.PAIRS:
            days = _days(paths[a], paths[b])
            model = [d for d in days if d.current[0]["phase"] == "MODEL"]
            plan = [d for d in days if d.current[0]["phase"] == "PLAN_CLOSE_3"]
            _check(model and plan and model[-1].current == plan[0].previous)
            full = _detail(days)
            late = _detail(plan)
            overall = sum(d.exact[0][2] for d in days)
            second = sum(d.exact[0][2] for d in plan)
            change = _gap(days[-1].current) - _gap(days[0].previous)
            increment = _gap(plan[-1].current) - _gap(plan[0].previous)
            result[f"{a}-{b}"] = {
                "full": full,
                "MODEL": _detail(model),
                "PLAN_CLOSE_3": late,
                "plan_basket_pct": (
                    _fmt(100 * second / overall) if overall and full["status"] == "OK" else None
                ),
                "plan_change_pct": _fmt(100 * increment / change) if change else None,
            }
    return result
