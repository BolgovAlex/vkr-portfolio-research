"""Резерв покупок и выручка к расчету на сохраненных исходах R23"""

from collections import Counter
from fractions import Fraction

from r187 import feed

FEE = Fraction(3, 10_000)
ZERO = Fraction(0)
WIDENINGS = ((0, 10), (10, 100), (0, 100))


def _check(condition):
    if not condition:
        raise ValueError("STOP несовместимый денежный учет")


def _number(value):
    _check(type(value) in (Fraction, int))
    return Fraction(value)


def _reserve(side, shares, limit):
    return shares * limit * (1 + FEE) if side == "BUY" else ZERO


def _case(r, reserve, limit, side, shares):
    scope, status = r.get("scope"), r.get("status")
    q, upper = r.get("q_lo"), r.get("q_hi")
    _check(type(q) is int and type(upper) is int and 0 <= q <= upper <= shares)
    if scope == "COMPLETE":
        _check(q == upper and status in ("FULL", "PARTIAL", "REJECT"))
        _check((q == 0) == (status == "REJECT"))
        _check((q == shares) == (status == "FULL"))
    else:
        _check(scope == "VISIBLE_ONLY" and status == "UNKNOWN")

    gross, fee, initial = (
        _number(r.get(key)) for key in ("gross_usd", "fee_usd", "initial_settled_usd")
    )
    _check(initial >= reserve == _number(r.get("initial_reserved_usd")))
    _check(fee == gross * FEE)
    if q:
        price = _number(r.get("vwap_usd"))
        _check(price > 0 and gross == q * price)
        _check(price <= limit if side == "BUY" else price >= limit)
    else:
        _check(gross == 0 and r.get("vwap_usd") is None)

    paid = gross + fee if side == "BUY" else ZERO
    pending = gross - fee if side == "SELL" else ZERO
    released = reserve - paid
    available = initial - paid
    _check(released >= 0)
    _check(pending == _number(r.get("final_unsettled_usd")))
    _check(released == _number(r.get("released_reserve_usd")))
    _check(available == _number(r.get("final_settled_usd")))

    case_id = r.get("case_id")
    _check(isinstance(case_id, str) and bool(case_id))
    return dict(
        case_id=case_id, scope=scope, paid_usd=paid, pending_usd=pending,
        available_usd=available, released_usd=released,
        available_at_submission_usd=initial - reserve,
        final_cash_known=scope == "COMPLETE",
    )


def _exact_cash(t):
    _check(type(t) is dict)
    s, orders, shares = t.get("signal"), t.get("orders"), t.get("shares")
    _check(type(s) is dict and type(orders) is dict)
    _check(type(shares) is int and shares > 0 and set(orders) == set(feed.OFFSETS))
    side = s.get("side")
    limits = s.get("limits")
    _check(side in ("BUY", "SELL") and type(limits) is dict and set(limits) == set(feed.OFFSETS))
    task_id = t.get("task_id")
    _check(isinstance(task_id, str) and bool(task_id))

    by_offset = {}
    for offset in feed.OFFSETS:
        limit = _number(limits[offset])
        _check(limit > 0)
        reserve = _reserve(side, shares, limit)
        group = orders[offset]
        _check(tuple(r["delay_ms"] for r in group) == feed.DELAYS)
        _check(len({r["order_id"] for r in group}) == 1)
        cases = {}
        for r in group:
            _check(feed.key(r) == feed.key(s) and r["shares"] == shares and r["offset_bp"] == offset)
            cases[str(r["delay_ms"])] = _case(r, reserve, limit, side, shares)

        by_offset[str(offset)] = dict(limit_usd=limit, reserve_usd=reserve, cases=cases)
    return dict(task_id=task_id, by_offset=by_offset)


def _jsonable(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def cash(t):
    """Показать отдельный счет для каждого отступа и каждой задержки"""
    try:
        return _jsonable(_exact_cash(t))
    except (KeyError, TypeError):
        raise ValueError("STOP несовместимая задача") from None


def _range(values):
    return dict(
        count=len(values),
        minimum_usd=min(values, default=None),
        maximum_usd=max(values, default=None),
    )


def _buys(records):
    premiums = [r["premium_usd"] for r in records if r["premium_usd"] is not None]
    counts = Counter(r["status"] for r in records)
    positive = sum(amount > 0 for amount in premiums)
    return dict(
        tasks=len(records),
        status_counts={status: counts[status] for status in (feed.PASS, feed.FAIL, feed.UNKNOWN)},
        without_verified=counts[feed.FAIL] + counts[feed.UNKNOWN],
        minimum_reserve_without_verified={
            status: _range([
                r["reserves"][str(r["baseline_offset"])] for r in records if r["status"] == status
            ])
            for status in (feed.FAIL, feed.UNKNOWN)
        },
        premium=_range(premiums),
        positive_premiums=positive,
        positive_premium_share=Fraction(positive, len(premiums)) if premiums else None,
        widening={
            f"{early}_to_{late}": _range([
                r["reserves"][str(late)] - r["reserves"][str(early)] for r in records
            ])
            for early, late in WIDENINGS
        },
    )


def _buy_task(t, view, fixed):
    reserves = {b: values["reserve_usd"] for b, values in view["by_offset"].items()}
    baseline = min(feed.OFFSETS, key=lambda offset: reserves[str(offset)])
    eligible = [offset for offset in feed.OFFSETS if fixed[offset] == feed.PASS]
    chosen = min(eligible, key=lambda offset: reserves[str(offset)], default=None)
    premium = None if chosen is None else reserves[str(chosen)] - reserves[str(baseline)]
    return dict(
        task_id=t["task_id"], shares=t["shares"], status=feed.any_of(fixed.values()),
        baseline_offset=baseline, passing_offset=chosen, premium_usd=premium,
        reserves=reserves, status_by_offset={str(offset): fixed[offset] for offset in feed.OFFSETS},
    )


def _example(t, r, view):
    offset, delay = str(r["offset_bp"]), str(r["delay_ms"])
    return dict(
        view["by_offset"][offset]["cases"][delay],
        task_id=t["task_id"], shares=t["shares"], offset_bp=r["offset_bp"], delay_ms=r["delay_ms"],
        q_lo=r["q_lo"], q_hi=r["q_hi"], gross_usd=r["gross_usd"], fee_usd=r["fee_usd"],
        reserve_usd=view["by_offset"][offset]["reserve_usd"],
        outcome=feed.outcome(r),
    )


def study():
    """Сопоставить денежные ограничения по размерам на прежних исходах"""
    tasks = feed.tasks()
    buys = []
    sale_scopes = {"COMPLETE": [], "VISIBLE_ONLY": []}
    first_visible_buy = first_exact_sale = None
    for t in tasks:
        view = _exact_cash(t)
        if t["signal"]["side"] == "BUY":
            buys.append(_buy_task(t, view, feed.fixed(t)))
        for offset in feed.OFFSETS:
            for r in t["orders"][offset]:
                if t["signal"]["side"] == "SELL":
                    row = view["by_offset"][str(offset)]["cases"][str(r["delay_ms"])]
                    sale_scopes[row["scope"]].append(row)
                    if first_exact_sale is None and row["scope"] == "COMPLETE" and row["pending_usd"] > 0:
                        first_exact_sale = _example(t, r, view)
                elif first_visible_buy is None and r["scope"] == "VISIBLE_ONLY":
                    first_visible_buy = _example(t, r, view)

    max_premium = max(
        (r for r in buys if r["premium_usd"] is not None), key=lambda r: r["premium_usd"], default=None,
    )
    return _jsonable(dict(
        tasks=len(tasks),
        buy=dict(
            overall=_buys(buys),
            by_size={str(size): _buys([r for r in buys if r["shares"] == size]) for size in feed.SIZES},
        ),
        sell_pending={
            scope: dict(
                all_cases=_range([r["pending_usd"] for r in records]),
                positive=_range([r["pending_usd"] for r in records if r["pending_usd"] > 0]),
                immediate_available=_range([r["available_usd"] for r in records]),
            )
            for scope, records in sale_scopes.items()
        },
        examples=dict(
            max_premium=max_premium,
            no_verified_limit=next((r for r in buys if r["status"] == feed.FAIL), None),
            visible_buy=first_visible_buy,
            exact_sale=first_exact_sale,
        ),
    ))
