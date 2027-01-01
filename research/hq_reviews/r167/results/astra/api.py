"""Единая начальная доля для всех сигналов одной пары R167"""

from fractions import Fraction as Q
from functools import lru_cache
from math import ceil

from r167 import feed

LOW, HIGH = Q(1, 4), Q(3, 4)
BUY, SELL = 1 + feed.F, 1 - feed.F
BASIS = 10000


def _supports(rows, name):
    """Опорные прямые нехватки с учетом истории при одной и той же доле"""
    months = []
    for row in rows:
        a, b = (row["books"][key] for key in name)
        opposed = [
            (abs(u), abs(v))
            for u, v in zip(a["d"], b["d"], strict=True)
            if u < 0 < v or v < 0 < u
        ]
        # Продажи уже включают отдельные выходы, в opposed они не входят
        months.append((
            BUY * a["P"] - a["C"] - feed.EPS,
            BUY * b["P"] - b["C"] - feed.EPS,
            a["S"], b["S"], opposed,
        ))

    @lru_cache(maxsize=16)
    def at(alpha):
        # Для min(alpha*u, (1-alpha)*v) выбираем активное плечо
        # Коэффициенты умножаются на alpha и 1-alpha соответственно
        ka = kb = feed.ZERO
        beta = 1 - alpha
        lines = []
        for a, b, sa, sb, opposed in months:
            xa = xb = feed.ZERO
            for u, v in opposed:
                if alpha * u <= beta * v:
                    xa += u
                else:
                    xb += v
            lines.append((
                a - BUY * xa - ka, b - BUY * xb - kb,
                SELL * (sa - xa), SELL * (sb - xb),
            ))
            ka += 2 * feed.F * xa
            kb += 2 * feed.F * xb
        return lines

    return at


def _interval(supports, bp):
    """Наибольший замкнутый отрезок допуска NET или None"""
    rho = Q(bp, BASIS)
    lo, hi = LOW, HIGH
    for left in (True, False):
        while True:
            x = lo if left else hi
            for a, b, sa, sb in supports(x):
                # Необходимо alpha*u + (1-alpha)*v <= 0
                u, v = a - rho * sa, b - rho * sb
                if max(u, v) <= 0:
                    continue
                if min(u, v) > 0:
                    return None
                edge = v / (v - u)
                if u > 0:
                    hi = min(hi, edge)
                else:
                    lo = max(lo, edge)
                if lo > hi:
                    return None
            if x == (lo if left else hi):
                break
    return lo, hi


def _equal_bp(rows, name):
    """Минимум для половин, включая месяцы без продаж"""
    need = 0
    for row in rows:
        p = row["pairs"][name]
        gap = BUY * p["P"] - p["C"] - p["K"] - feed.EPS
        if gap > 0:
            credit = SELL * p["S"]
            feed.require(gap <= credit, "STOP - недостаточно полного зачета")
            need = max(need, ceil(BASIS * gap / credit))
    return need


def _free_bp(interval, equal):
    """Первый допустимый узел по зачету, доля капитала остается непрерывной"""
    no, yes = -1, equal
    feed.require(interval(yes) is not None, "STOP - потеря допустимых половин")
    while yes - no > 1:
        mid = (no + yes) // 2
        if interval(mid) is None:
            no = mid
        else:
            yes = mid
    return yes


def _check_edges(rows, name, edges, bp):
    """Прямые платежи на обеих границах, без опорных прямых"""
    for alpha in set(edges):
        saved = feed.ZERO
        for row in rows:
            a, b = (row["books"][key] for key in name)
            p = feed.merge(a, b, alpha, saved)
            gap = feed.gaps(a, b, p, Q(bp, BASIS))["NET"]
            feed.require(gap <= feed.EPS, "STOP - платеж на границе")
            saved += p["saving"]


def _pair(rows, name) -> dict:
    supports = _supports(rows, name)

    @lru_cache(maxsize=None)
    def interval(bp):
        return _interval(supports, bp)

    def halves_fit(bp):
        edges = interval(bp)
        return edges is not None and edges[0] <= feed.HALF <= edges[1]

    equal = _equal_bp(rows, name)
    feed.require(
        halves_fit(equal) and (equal == 0 or not halves_fit(equal - 1)),
        "STOP - граница зачета для половин",
    )
    free = _free_bp(interval, equal)
    _check_edges(rows, name, interval(free), free)
    grid = {}
    for pct in feed.GRID:
        rho = Q(pct, 100)
        pool = net = 0
        for row in rows:
            a, b = (row["books"][key] for key in name)
            gaps = feed.gaps(a, b, row["pairs"][name], rho)
            pool += int(gaps["POOL"] <= feed.EPS)
            net += int(gaps["NET"] <= feed.EPS)
        bp = pct * 100
        edges = interval(bp)
        feed.require(halves_fit(bp) == (net == len(rows)) == (bp >= equal), "STOP - половины")
        feed.require((edges is not None) == (bp >= free), "STOP - свободная доля")
        grid[str(pct)] = dict(pool_ok=pool, net_ok=net, any_alpha=edges is not None)
    crossed = sum(row["pairs"][name]["X"] > feed.EPS for row in rows)
    return dict(n=len(rows), crossed=crossed, grid=grid, improves=free < equal)


def frontier(rows):
    """Только счетчики и статусы, без точных границ и отдельных сигналов"""
    return {name: _pair(rows, name) for name in feed.PAIRS}
