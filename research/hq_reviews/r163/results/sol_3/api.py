"""Предел финансирования SYM при обычном и дополнительном сроке расчета"""

from math import fsum, isclose, isfinite
from typing import NamedTuple

from r163 import feed


class Stop(ValueError):
    """Нарушение входа или денежного тождества"""


class Limits(NamedTuple):
    ordinary: float
    late: float
    pretrade: float


def requirements(entries, fee, rho, budget=feed.K):
    """Требования на единицу начального капитала размещенной книги"""
    if budget < 0:
        raise Stop("Неверное число дорогих месяцев")
    prices = feed.SYM if budget else (feed.BASE,)
    ordinary = late = pretrade = 0.0
    previous = None
    deferred = 1 - rho / 100
    for e in entries:
        base = e["base"][fee]
        if not isfinite(base) or base <= 0 or e["cash"] < -feed.EPS:
            raise Stop("Неверный входящий капитал или остаток денег")
        if budget and e["points"][fee, feed.HOT]["A"] > e["points"][fee, feed.BASE]["A"]:
            raise Stop("Дорогая цена подняла множитель после затрат")

        demand = tuple(feed.demand(e, fee, price, rho) for price in prices)
        ordinary = max(ordinary, *(base * d for d in demand))
        if previous is None:
            late = ordinary
            pretrade = max(0.0, -base * e["cash"])
        else:
            prev_base = previous["base"][fee]
            for i, prev_price in enumerate(prices):
                point = previous["points"][fee, prev_price]
                actual_base = prev_base * point["A"] * previous["G"]
                if prev_price == feed.BASE and not isclose(
                    actual_base, base, rel_tol=1e-9, abs_tol=1e-12
                ):
                    raise Stop("Нарушен перенос входящего капитала")
                v = base if prev_price == feed.BASE else actual_base
                closing_cash = prev_base * fsum((previous["cash"], point["proceeds"], -point["payment"]))
                if abs(v * e["cash"] - closing_cash) > feed.EPS + 1e-12 * prev_base:
                    raise Stop("Нарушен перенос кассы между пакетами")
                pending = prev_base * deferred * point["proceeds"]
                pretrade = max(pretrade, fsum((pending, -v * e["cash"])))
                for j, d in enumerate(demand):
                    if i + j <= budget:
                        # Знак текущей потребности сохраняется до суммы с прежним требованием
                        late = max(late, fsum((pending, v * d)))
        previous = e
    return Limits(ordinary, late, pretrade)


def delay(rows):
    result = {}
    for fee in feed.FEES:
        books = {}
        for book in feed.BOOKS:
            entries = tuple(r["books"][book] for r in rows)
            rhos = {}
            for rho in feed.GRID:
                limits = requirements(entries, fee, rho)
                sym = [feed.funded(limits.ordinary, u) for u in feed.GRID]
                late = [feed.funded(limits.late, u) for u in feed.GRID]
                if any(
                    ok and (not normal or not feed.funded(limits.pretrade, u))
                    for u, normal, ok in zip(feed.GRID, sym, late, strict=True)
                ):
                    raise Stop("Противоречие срока оплаты или кассы до пакета")
                rhos[str(rho)] = dict(sym=sym, late=late)
            books[book] = rhos
        result[str(fee)] = books
    return result
