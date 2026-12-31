"""Сокращение только покупок при ограничении доступной кассы"""

from fractions import Fraction as Q
from math import isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as archive
from r145 import feed as accounts
from r148 import feed as old

BOOKS, DAYS, EPS = old.BOOKS, old.DAYS, old.EPS
ZERO, ONE, KEEP = old.ZERO, old.ONE, old.KEEP
require, rates, growth = old.require, old.rates, old.growth
LEVELS, point = old.LEVELS, old.point


def trim(row, full, pct):
    """Сохранить продажи, пропорционально уменьшить положительные заявки"""
    require(type(pct) is int and pct in LEVELS, "Доступность выручки")
    u, v = rates(0)
    available = 1 - sum(row["c"], row["e"]) + Q(pct, 100) * (1 - v) * full["sells"]
    required = (1 + u) * full["buys"]
    require(available >= 0, "Деньги до покупок")
    factor = min(ONE, available / required) if required else ONE
    q = tuple(
        min(c, x) + factor * max(ZERO, x - c)
        for x, c in zip(full["q"], row["c"], strict=True)
    )
    return dict(**point(row, q, pct), factor=factor)


def prepare(src):
    row = old.prepare(src)
    full = row["plans"][100]
    for pct, p in row["plans"].items():
        require((p is None) == (full is None), "Статус")
        if p is None:
            continue
        k = trim(row, full["best"], pct)
        require(min(*k["margins"], k["free"]) >= 0, "Недопустимый контроль")
        require(k["sells"] == full["best"]["sells"], "Изменились продажи")
        require(pct != 100 or k["q"] == full["best"]["q"], "Полный расчет")
        p["simple"] = k
    return row


def walk(root, *, outcomes=False):
    stream = archive.events(root, with_close=outcomes, through=DAYS[-2])
    histories = {b: [] for b in BOOKS}
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, item = next(stream)
        require(
            kind == "signal" and (item["job"]["day"], item["job"]["end"]) == (day, end),
            "Сигнал",
        )
        pending = tuple(prepare(r) for r in accounts.decisions(item, histories))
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
