"""Максимальная стоимость акций с учетом кассы до проведения продаж"""

from fractions import Fraction as Q
from math import isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r147 import feed as old
from r147.results.sol_3.api import funded_vectors

BOOKS, DAYS, EPS = old.BOOKS, old.DAYS, old.EPS
ZERO, ONE, KEEP = old.ZERO, old.ONE, old.KEEP
require, rates, growth = old.require, old.rates, old.growth
LEVELS = (0, 50, 100)


def point(row, q, pct, slip_bp=0):
    """План и запас доступных денег в долях входящей стоимости"""
    require(type(pct) is int and pct in LEVELS, "Доступность выручки")
    u, v = rates(slip_bp)
    p = old.point(row, q, slip_bp)
    free = 1 - sum(row["c"], row["e"])
    return dict(
        **p, free=free + Q(pct, 100) * (1 - v) * p["sells"] - (1 + u) * p["buys"]
    )


def knots(a, c):
    """Узлы h, суммы допустимых вложений A и доступных без покупок B"""
    held = tuple(min(x, y) for x, y in zip(a, c, strict=True))
    return tuple(
        (h, sum((min(x, h) for x in a), ZERO), sum((min(x, h) for x in held), ZERO))
        for h in sorted({ZERO, *a, *held})
    )


def frontier(nodes, U, u, v, share):
    """Точки смены ограничения по деньгам и по допустимым целям"""
    r = share * (1 - v)
    previous = None
    for h, A, B in nodes:
        cash = (1 - U + r * U + (1 + u - r) * B) / (1 + u)
        d = A - cash
        if previous is not None:
            h0, a0, b0, d0 = previous
            if d * d0 < 0:
                t = d0 / (d0 - d)
                yield h0 + t * (h - h0), a0 + t * (A - a0), b0 + t * (B - b0)
        yield h, min(A, cash), B
        previous = h, A, B, d


def solve(row, a, pct, slip_bp=0, nodes=None):
    """Максимум Y и первый h, на котором он достижим"""
    require(type(pct) is int and pct in LEVELS, "Доступность выручки")
    u, v = rates(slip_bp)
    U = sum(row["c"], row["e"])
    require(0 <= U <= 1 and all(x >= 0 for x in a), "Позиции")
    require(min(old.point(row, a, slip_bp)["margins"][2:]) >= 0, "Исходные лимиты")
    require((u + v) * sum(x > 0 for x in a) < KEEP * (1 - v), "Область монотонности")
    if 1 - v * U < max(row["due"], row["remaining"]):
        return None
    nodes = knots(a, row["c"]) if nodes is None else nodes
    best_h = best_y = ZERO
    prev = None
    for h, Y, B in frontier(nodes, U, u, v, Q(pct, 100)):
        net = 1 - v * U - u * Y + (u + v) * B
        risk = KEEP * (Y - h)
        margins = (
            net - Y + risk - row["due"],
            net - Y + (1 - v) * risk - row["remaining"],
            net / 10 - h,
        )
        if min(margins) < 0:
            require(prev is not None, "Недопустимый выход")
            h0, y0, left = prev
            t = min(l / (l - r) for l, r in zip(left, margins, strict=True) if r < 0)
            h, Y = h0 + t * (h - h0), y0 + t * (Y - y0)
            if Y > best_y:
                best_h, best_y = h, Y
            break
        if Y > best_y:
            best_h, best_y = h, Y
        prev = h, Y, margins
    upper = tuple(min(x, best_h) for x in a)
    kept = tuple(min(x, y) for x, y in zip(upper, row["c"], strict=True))
    basic = sum(kept, ZERO)
    space = sum(upper, ZERO) - basic
    require(basic <= best_y <= basic + space, "Восстановление объема")
    fraction = (best_y - basic) / space if space else ZERO
    q = tuple(y + fraction * (x - y) for x, y in zip(upper, kept, strict=True))
    p = point(row, q, pct, slip_bp)
    require(
        p["stock"] == best_y and p["high"] == best_h and p["buys"] == best_y - basic,
        "Достижимость",
    )
    require(min(*p["margins"], p["free"]) >= 0, "Допуск")
    return p


def prepare(src):
    row = old.prepare(src)
    nodes = knots(row["a"], row["c"])
    plans = {}
    for pct in LEVELS:
        best = solve(row, row["a"], pct, nodes=nodes)
        controls = funded_vectors(row, pct)
        if best is None:
            require(controls is None, "Отказ")
            plans[pct] = None
            continue
        arms = {name: point(row, arm.q, pct) for name, arm in controls.items()}
        for name, p in arms.items():
            require(
                min(*p["margins"], p["free"]) >= 0
                and p["free"] == controls[name].margin,
                "Контроль",
            )
        winner = max(
            arms, key=lambda k: (arms[k]["stock"], -arms[k]["cost"], k == "ray")
        )
        require(best["stock"] >= arms[winner]["stock"], "Преимущество по объему")
        plans[pct] = dict(**arms, best=best, winner=winner)
    if plans[100] is not None:
        y = [plans[p]["best"]["stock"] for p in LEVELS]
        require(y[0] <= y[1] <= y[2] == row["clip"]["stock"], "Полный расчет")
    return dict(**row, plans=plans)


def walk(root, *, outcomes=False):
    stream = old.archive.events(root, with_close=outcomes, through=DAYS[-2])
    histories = {b: [] for b in BOOKS}
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, item = next(stream)
        require(
            kind == "signal" and (item["job"]["day"], item["job"]["end"]) == (day, end),
            "Сигнал",
        )
        pending = tuple(prepare(r) for r in old.accounts.decisions(item, histories))
        if not outcomes:
            yield from pending
            continue
        kind, closed = next(stream)
        require(
            kind == "close" and (closed["day"], closed["end"]) == (day, end), "Закрытие"
        )
        r = tuple(closed["actual"])
        require(all(v is not None and isfinite(v) and v >= -1 for v in r), "Изменения")
        for p in pending:
            yield dict(**p, r=r)
    require(next(stream, None) is None, "Граница")


def scope(rows):
    return {
        book: {
            str(pct): sum(
                r["plans"][pct] is not None for r in rows if r["book"] == book
            )
            for pct in LEVELS
        }
        for book in BOOKS
    }
