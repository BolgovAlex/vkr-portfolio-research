"""Максимальный расход по плану при независимых ответах"""

from fractions import Fraction

from r205 import feed


DEN = 10_000
PACKAGE_BP = 25
PRIMARY_BP = 100
MAX_ORDER_BP = 10_000


def _bounds(orders, b):
    for name, order in orders.items():
        price = feed.boundary(order, b) if b is not None else order["limit"]
        unit = 0 if price is None else feed.cost(order, price)
        if b is not None:
            feed.require(unit <= b * order["m"], "расход выше ценового бюджета")
        sent = order["sent"]
        q = sent if unit > 0 else 0
        yield name, sent, price, q, abs(q) * unit


def _total(orders, b):
    return sum(expense for _, _, _, _, expense in _bounds(orders, b))


def _meets(worst, start):
    return worst * DEN <= PACKAGE_BP * start if start else None


def _money(worst, start):
    return {
        "worst": worst,
        "worst_bp": str(Fraction(worst * DEN, start)) if start else None,
        "meets_25": _meets(worst, start),
    }


def _package(orders, b, start, *, witness=False):
    buy = sell = blocked = zeroed = 0
    fills = {}
    for name, sent, bound, q, expense in _bounds(orders, b):
        if sent > 0:
            buy += expense
        else:
            sell += expense
        blocked += bound is None
        zeroed += q == 0 and bound is not None
        if witness:
            fills[name] = dict(q=q, price=bound if q else None, bound=bound, cost=expense)
    result = dict(_money(buy + sell, start), worst_buy=buy, worst_sell=sell,
                  blocked=blocked, zeroed=zeroed)
    if witness:
        result["witness"] = fills
    return result


def _max_budget(orders, start, original_worst):
    if not start:
        return None
    if _meets(original_worst, start):
        return MAX_ORDER_BP

    lo, hi = 0, MAX_ORDER_BP
    while lo < hi:
        b = (lo + hi + 1) // 2
        if _meets(_total(orders, b), start):
            lo = b
        else:
            hi = b - 1
    return lo


def risk(p, b):
    """Точный максимум относительно сигнала и допустимый бюджет пакета"""
    feed.require(type(b) is int and 0 <= b <= MAX_ORDER_BP, "бюджет")
    start, orders = p["start"], p["orders"]
    feed.require(start is None or (type(start) is int and start >= 0), "начальный капитал")
    current = _package(orders, b, start, witness=True)
    original = _package(orders, None, start)
    return dict(
        current, budget_bp=b, status="PASS" if start else "UNKNOWN",
        max_budget=_max_budget(orders, start, original["worst"]), original=original,
    )


def _counts(rows):
    measures = [Fraction(row["worst_bp"]) for row in rows if row["worst_bp"] is not None]
    maximum = max(measures, default=None)
    return dict(
        n=len(rows),
        pass_25=sum(row["meets_25"] is True for row in rows),
        fail_25=sum(row["meets_25"] is False for row in rows),
        unknown=sum(row["meets_25"] is None for row in rows),
        touches_25=sum(measure == PACKAGE_BP for measure in measures),
        peak_bp=None if maximum is None else str(maximum),
    )


def _edge(p, budget):
    def at(b):
        return dict(_package(p["orders"], b, p["start"]), budget_bp=b)
    return {
        "last_ok": at(budget),
        "first_failure": at(budget + 1) if budget < MAX_ORDER_BP else None,
    }


def _summary_by_book(plans, cases):
    result = {}
    for book in feed.BOOKS:
        keys = [key for key, p in plans.items() if p["book"] == book]
        rows = [cases[key] for key in keys]
        tightest = min(
            (key for key in keys if cases[key]["max_budget"] is not None),
            key=lambda key: (cases[key]["max_budget"], key),
            default=None,
        )
        result[book] = dict(
            at_100=_counts(rows), original=_counts([row["original"] for row in rows]),
            grid={str(b): _counts([row["grid"][str(b)] for row in rows]) for b in feed.BUDGETS},
            tightest=(
                dict(id=tightest, **_edge(plans[tightest], cases[tightest]["max_budget"]))
                if tightest is not None else None
            ),
        )
    return result


def study():
    """Проверить только исходные планы, по пакету и книге"""
    plans = feed.plans()
    feed.require(
        len(plans) == 36 and all(key == p["id"] and p["book"] in feed.BOOKS for key, p in plans.items()),
        "панель планов",
    )
    cases = {}
    for key, p in sorted(plans.items()):
        result = risk(p, PRIMARY_BP)
        grid = {}
        for b in feed.BUDGETS:
            row = result if b == PRIMARY_BP else _package(p["orders"], b, p["start"])
            grid[str(b)] = {k: row[k] for k in ("worst", "worst_bp", "meets_25", "worst_buy", "worst_sell", "blocked")}
        cases[key] = dict(result, book=p["book"], signal=p["signal"], grid=grid)

    rows = list(cases.values())
    return {
        "cases": cases,
        "summary": {
            "orders": sum(len(p["orders"]) for p in plans.values()),
            "at_100": _counts(rows),
            "original": _counts([row["original"] for row in rows]),
            "by_book": _summary_by_book(plans, cases),
        },
    }
