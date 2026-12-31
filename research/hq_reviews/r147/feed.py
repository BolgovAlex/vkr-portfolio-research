"""Два способа сокращения позиций при потере одной бумаги"""

from fractions import Fraction as Q
from math import fsum, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as archive
from r145 import feed as accounts
from r146 import feed as old

BOOKS, DAYS, EPS = old.BOOKS, old.DAYS, old.EPS
ZERO, ONE, require = old.ZERO, old.ONE, old.require
FEE = Q(1, 1000)
KEEP = Q(3, 4)


def rates(slip_bp):
    require(type(slip_bp) is int and slip_bp in (0, 100), "Смещение цены")
    s = Q(slip_bp, 10000)
    return (1 + s) * (1 + FEE) - 1, old.sale_cost(10, slip_bp)


def point(row, q, slip_bp=0):
    """Расходы и запасы для фиксированного набора номиналов"""
    u, v = rates(slip_bp)
    require(all(isinstance(x, Q) and x >= 0 for x in q), "Номиналы")
    orders = tuple(x - c for x, c in zip(q, row["c"], strict=True))
    buys = sum((x for x in orders if x > 0), ZERO)
    sells = row["e"] - sum((x for x in orders if x < 0), ZERO)
    cost = u * buys + v * sells
    stock = sum(q, ZERO)
    high = max(q, default=ZERO)
    cash = 1 - cost - stock
    residue = KEEP * (stock - high)
    margins = (
        cash + residue - row["due"],
        cash + (1 - v) * residue - row["remaining"],
        (1 - cost) / 10 - high,
        4 * (1 - cost) / 5 - stock,
    )
    return dict(
        q=tuple(q),
        buys=buys,
        sells=sells,
        cost=cost,
        stock=stock,
        high=high,
        cash=cash,
        margins=margins,
    )


def ceiling(row, a, slip_bp=0):
    """Максимальный номинал с единым верхним пределом на бумагу"""
    u, v = rates(slip_bp)
    n = sum(x > 0 for x in a)
    require(
        (u + v) * max(0, n - 1) <= KEEP * (1 - v) and n * max(u, v) < 10,
        "Нет доказательства при таком числе бумаг",
    )
    end = point(row, a, slip_bp)
    require(min(end["margins"][2:]) >= 0, "Обычные лимиты")
    if min(end["margins"]) >= 0:
        return end

    def at(t):
        return point(row, tuple(min(x, t) for x in a), slip_bp)

    left = at(ZERO)
    if min(left["margins"]) < 0:
        return None
    knots = set(a)
    knots.update(c for c, x in zip(row["c"], a, strict=True) if 0 < c < x)
    for t in sorted(knots - {ZERO}):
        right = at(t)
        if min(right["margins"]) < 0:
            share = min(
                l / (l - r)
                for l, r in zip(left["margins"], right["margins"], strict=True)
                if r < 0
            )
            p = at(left["high"] + share * (t - left["high"]))
            require(
                min(p["margins"]) == 0 and min(p["margins"][:2]) == 0, "Касание защиты"
            )
            return p
        left = right
    raise ValueError("Не найден предел")


def pair(row, slip_bp=0):
    before = old.size(row, 1, old.SHOCK, 10, slip_bp)

    def from_scale(p):
        return point(row, tuple(p["scale"] * x for x in row["x"]), slip_bp)

    a = from_scale(before["cap"])["q"]
    clip = ceiling(row, a, slip_bp)
    ray = None
    if before["plan"] is not None:
        ray = from_scale(before["plan"])
        require(
            ray["cost"] == before["plan"]["cost"] and min(ray["margins"]) >= 0,
            "Пропорциональное сокращение",
        )
        require(
            clip is not None and ray["stock"] <= clip["stock"] <= sum(a, ZERO),
            "Сопоставление вложений",
        )
    else:
        require(clip is None, "Несогласованный отказ")
    return dict(a=a, clip=clip, ray=ray, status=before["status"])


def prepare(src):
    row = {k: src[k] for k in ("book", "day", "end", "ready", "history", "c", "e", "x")}
    due, remaining = old.obligations(row["history"])
    require(max(due, remaining) == src["D"], "Сроки")
    row.update(due=due, remaining=remaining)
    return dict(**row, **pair(row))


def growth(plan, row):
    g = fsum(
        (
            float(1 - plan["cost"]),
            *(float(x) * r for x, r in zip(plan["q"], row["r"], strict=True)),
        )
    )
    require(isfinite(g) and g > 0, "Множитель")
    return g


def walk(root):
    stream = archive.events(root, with_close=True, through=DAYS[-2])
    histories = {b: [] for b in BOOKS}
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, item = next(stream)
        require(
            kind == "signal" and (item["job"]["day"], item["job"]["end"]) == (day, end),
            "Сигнал",
        )
        pending = tuple(prepare(r) for r in accounts.decisions(item, histories))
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
    return old.scope(rows)
