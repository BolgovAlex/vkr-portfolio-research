"""Одна разовая проверка, отдельно до и после исхода"""

from math import fsum, isfinite, log, log1p

from r136 import feed
from r136.results.sol_4.api import ISSUE_CAP, STOCK_CAP, TOL, bounds, package

CONTROLS = ("full", "half", "history")
SHIFTS = (1, 10, 50)
CHECK_SHIFT = 10 / 10_000


def direct_check(s, order, joint):
    """Независимый денежный счет по фактической цене каждой стороны"""
    incoming_cash = fsum((1.0, -s["e"], *(-c for c in s["c"])))
    buy = order.buys * (1 + CHECK_SHIFT)
    sale = order.sales * (1 - CHECK_SHIFT)
    commission = s["t"] * fsum((buy, sale))
    cash = fsum((incoming_cash, -buy, sale, -commission))
    nav = fsum((order.stock, cash))
    margin = min(cash, STOCK_CAP * nav - order.stock, ISSUE_CAP * nav - order.largest)
    direct = margin >= 0
    predicted = joint >= CHECK_SHIFT
    borderline = abs(margin) <= TOL
    if direct != predicted and not borderline:
        raise ValueError("DIRECT_STRESS_CHECK")
    return direct, borderline, direct != predicted


def on_signal(s):
    """Зафиксировать пакеты и границы до выдачи последующего наблюдения"""
    orders = {name: package(s, name) for name in feed.RULES}
    if any(
        abs(order.turnover - feed.turnover(s["c"], s["e"], s["weights"][name])) > TOL
        for name, order in orders.items()
    ):
        raise ValueError("TURNOVER_CHECK")
    if s["t"] != feed.BASE:
        return orders, None
    tests = {}
    for name, order in orders.items():
        limit = bounds(order)
        trimmed = bounds(order, zero_band=True)
        direct = direct_check(s, order, limit.joint)
        tests[name] = limit, trimmed, direct
    return orders, tests


def growth(s, orders, actual):
    """Стабильная разность лог-роста на известных долях и тех же будущих исходах"""
    if len(actual) != len(s["x"]) or any(r is not None and (not isfinite(r) or r < -1) for r in actual):
        raise ValueError("CLOSE_OUTCOMES")
    weights = s["weights"]
    navs = {}
    for name in (*CONTROLS, "robust"):
        w = weights[name]
        if any(v > 0 and r is None for v, r in zip(w, actual, strict=True)):
            navs[name] = None
        else:
            result = fsum((1, -orders[name].fee, *(v * r for v, r in zip(w, actual, strict=True) if v > 0)))
            if result <= 0 or not isfinite(result):
                raise ValueError("CLOSE_NAV")
            navs[name] = result

    gaps = {}
    for name in CONTROLS:
        if navs["robust"] is None or navs[name] is None:
            gaps[name] = None
            continue
        dr = (
            (a - b) * r for a, b, r in zip(weights["robust"], weights[name], actual, strict=True)
            if a != b
        )
        delta = fsum((orders[name].fee - orders["robust"].fee, *dr))
        answer = log1p(delta / navs[name])
        if s["t"] == feed.BASE and name == "full":
            if abs(answer - (log(navs["robust"]) - log(navs[name]))) > TOL:
                raise ValueError("DIRECT_LOG_CHECK")
        gaps[name] = answer
    return gaps


def describe(s, decision, actual):
    orders, stressed = decision
    minimum, full, robust = (orders[name] for name in ("floor", "full", "robust"))
    optional = fsum((full.turnover, -minimum.turnover))
    used = fsum((robust.turnover, -minimum.turnover))
    if optional < -TOL or used < -TOL or used > optional + TOL or abs(full.stock - robust.stock) > TOL:
        raise ValueError("OPTIONAL_TURNOVER")
    return {
        "ready": s["ready"], "lambda": s["lambdas"]["robust"], "dh": s["dh"], "db": s["db"],
        "weights": s["weights"]["robust"], "end": s["end"],
        "target_stock": full.stock, "target_scale_cut": 1 - s["a"],
        "optional": max(0.0, optional), "optional_used": max(0.0, used),
        "optional_saved": max(0.0, full.turnover - robust.turnover),
        "growth": growth(s, orders, actual), "orders": orders, "stressed": stressed,
    }
