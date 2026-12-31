"""Допуск по первому стрессовому месяцу и возможность последующего выхода"""

from fractions import Fraction as Q
from math import isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r145 import feed as old

BOOKS, DAYS, KEEP, EPS = old.BOOKS, old.DAYS, old.KEEP, old.EPS
ZERO, ONE = old.ZERO, old.ONE
require, point, growth = old.require, old.point, old.growth
SHOCK = Q(1, 4)


def obligations(history):
    require(1 <= len(history) <= 12 and min(history) > 0, "История капитала")
    due = KEEP * history[0] / history[-1] if len(history) == 12 else ZERO
    remaining = KEEP * max(history[-11:]) / history[-1]
    return due, remaining


def sale_cost(fee_bp, slip_bp):
    require(
        type(fee_bp) is int
        and type(slip_bp) is int
        and 0 <= fee_bp <= 100
        and 0 <= slip_bp <= 100,
        "Тариф",
    )
    return ONE - (ONE - Q(fee_bp, 10000)) * (ONE - Q(slip_bp, 10000))


def surviving(row, plan, k):
    require(type(k) is int and k in (0, 1, 2), "Число обнулений")
    return plan["scale"] * sum(sorted(row["x"], reverse=True)[k:], ZERO)


def slacks(row, plan, k, m, z):
    require(ZERO <= m <= ONE and ZERO <= z <= SHOCK, "Условия стресса")
    r = (ONE - m) * surviving(row, plan, k)
    return (
        plan["cash"] + r - row["due"],
        plan["cash"] + (ONE - z) * r - row["remaining"],
        plan["name_slack"],
        plan["stock_slack"],
    )


def tolerance(row, plan, k, z):
    """Наибольшее допустимое падение выживших бумаг без изменения плана"""
    require(
        ZERO <= z <= SHOCK and min(plan["name_slack"], plan["stock_slack"]) >= 0,
        "Контрольная структура",
    )
    rest = surviving(row, plan, k)
    needed = max(
        ZERO, row["due"] - plan["cash"], (row["remaining"] - plan["cash"]) / (ONE - z)
    )
    if needed > rest:
        return None
    return ONE - needed / rest if rest else ONE


def size(row, k=1, m=SHOCK, fee_bp=10, slip_bp=0):
    """Наибольшая доля предложения при заданных границах падения"""
    require(isinstance(m, Q) and m in (SHOCK, ONE), "Вне двух заданных шоков")
    z = sale_cost(fee_bp, slip_bp)
    cap = old.protect(row, ZERO, fee_bp, slip_bp)["plan"]
    require(cap is not None, "Базовая ликвидация")

    def at(lam):
        p = point(row, lam, fee_bp, slip_bp)
        return p, slacks(row, p, k, m, z)

    if min(slacks(row, cap, k, m, z)) >= 0:
        return dict(status="FULL", plan=cap, cap=cap)
    left, h = at(ZERO)
    if min(h) < 0:
        return dict(status="STOP", plan=None, cap=cap)
    # Правее нуля ищем первое нарушение до базового потолка
    knots = sorted(
        {
            c / v
            for v, c in zip(row["x"], row["c"], strict=True)
            if v and 0 < c < v * cap["scale"]
        }
    )
    for lam in [*knots, cap["scale"]]:
        right, g = at(lam)
        if min(g) < 0:
            fraction = min(a / (a - b) for a, b in zip(h, g, strict=True) if b < 0)
            p, margin = at(left["scale"] + fraction * (lam - left["scale"]))
            require(min(margin[:2]) == 0 and min(margin) >= 0, "Граница защиты")
            return dict(status="CUT", plan=p, cap=cap)
        left, h = right, g
    raise ValueError("Нет точки пересечения")


def prepare(src):
    # Поля исходного решения доступны до чтения последующей оценки
    row = {
        key: src[key]
        for key in ("book", "day", "end", "ready", "history", "c", "e", "x")
    }
    due, remaining = obligations(row["history"])
    require(max(due, remaining) == src["D"], "Покрытие обязательств")
    row.update(due=due, remaining=remaining)
    main = size(row)
    cap = main["cap"]
    edge = tolerance(row, cap, 1, sale_cost(10, 0))
    require(
        (edge is not None and edge >= SHOCK) == (main["status"] == "FULL"),
        "Обратная граница",
    )
    wipe = old.protect(row, src["D"], 10, 0)["plan"]
    if wipe is not None:
        require(
            main["plan"] is not None and main["plan"]["scale"] >= wipe["scale"],
            "Сравнение с полным обнулением",
        )
    return dict(
        **row, cap=cap, guard=main["plan"], status=main["status"], edge=edge, wipe=wipe
    )


def walk(root):
    stream = old.previous.events(root, with_close=True, through=DAYS[-2])
    histories = {b: [] for b in BOOKS}
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, item = next(stream)
        require(
            kind == "signal" and (item["job"]["day"], item["job"]["end"]) == (day, end),
            "Сигнал",
        )
        pending = tuple(prepare(r) for r in old.decisions(item, histories))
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
            key: sum(r["status"] == key for r in rows if r["book"] == book)
            for key in ("FULL", "CUT", "STOP")
        }
        for book in BOOKS
    }
