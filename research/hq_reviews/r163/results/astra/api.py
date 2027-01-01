"""Гарантия оплаты при зачислении всей отложенной выручки до следующего сигнала"""

from fractions import Fraction
from math import isfinite

from r163 import feed


def _boundary(need):
    """Точная доля для переданной суммы и верхний предел с допуском кассы"""
    feed.require(isfinite(need) and need >= 0, "STOP потребность")
    d = Fraction(need)
    eps = Fraction(feed.EPS)
    exact = 1 / (1 + d)
    allowed = min(Fraction(1), (1 + eps) * exact)
    feed.require(exact * d == 1 - exact, "STOP точная граница")
    feed.require(allowed * d <= 1 - allowed + eps, "STOP касса на границе")
    if allowed < 1:
        above = min(Fraction(1), allowed + eps * exact)
        feed.require(above * d > 1 - above + eps, "STOP превышение границы")
    return exact, allowed


def _peaks(entries, fee, rho):
    # Все предыдущие цены исходные. В текущем месяце достаточно одной вершины
    peaks = {price: 0.0 for price in feed.BOX}
    for entry in entries:
        v = entry["base"][fee]
        for price in feed.BOX:
            use = v * feed.demand(entry, fee, price, rho)
            feed.require(isfinite(use) and v > 0, "STOP входящий счет")
            peaks[price] = max(peaks[price], use)
    return dict(sym=max(peaks[p] for p in feed.SYM), box=max(peaks.values()))


def capacity(rows) -> dict:
    """Возвращает только статусы сетки, без порогов и индивидуальных максимумов"""
    rows = tuple(rows)
    feed.require(bool(rows), "STOP пустой календарь")
    result = {}
    for fee in feed.FEES:
        books = {}
        for book in feed.BOOKS:
            entries = [r["books"][book] for r in rows]
            grid = {}
            for rho in feed.GRID:
                needs = _peaks(entries, fee, rho)
                flags = {}
                for mode, d in needs.items():
                    # Проверка границы отделена от округления платежа на сетке
                    _boundary(d)
                    flags[mode] = [feed.funded(d, pct) for pct in feed.GRID]
                grid[str(rho)] = flags
            books[book] = grid
        result[str(fee)] = books
    return result
