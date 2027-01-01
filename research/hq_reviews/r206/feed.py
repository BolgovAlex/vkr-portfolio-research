"""R206. Раздельные денежные пределы цен для сохраненной очереди"""

import json
from pathlib import Path
from r205.feed import (
    USD,
    CENT,
    BOOKS,
    FEE_BP,
    FIRST_SCENARIO,
    require,
    ceiling,
    cost,
    reserve,
    rate,
    combine,
    lines,
)

HERE = Path(__file__).resolve().parent
LIMIT_BP = 25
INPUTS = tuple(
    f"research/hq_reviews/r205/{v}"
    for v in (
        "feed.py",
        "results/sol_1/api.py",
        "shared/plans.json",
        "shared/replies.json",
    )
)


def plans():
    return json.loads((HERE / "shared/plans.json").read_text(encoding="utf-8"))


def replies():
    return json.loads((HERE / "shared/replies.json").read_text(encoding="utf-8"))


def cases():
    ps, rs = plans(), replies()
    require(len(ps) == 36 and ps.keys() == rs.keys(), "набор решений")
    for k in sorted(ps):
        yield combine(ps[k], rs[k])


def allowance(p, b=LIMIT_BP):
    """Доступный целый расход пакета в миллионных USD"""
    require(
        type(b) is int and b >= 0 and type(p["start"]) is int and p["start"] > 0,
        "предел счета",
    )
    return p["start"] * b // 10000


def cap(o, money):
    """Самая мягкая цена на сетке в пределах суммы на всю строку"""
    require(type(money) is int and money >= 0, "сумма по заявке")
    m, L, s = (o[k] for k in ("m", "limit", "sent"))
    require(
        all(type(v) is int for v in (m, L, s)) and min(m, L) > 0 and s != 0, "заявка"
    )
    unit = money // abs(s)
    if s > 0:
        return min(L, (m * CENT + unit) // (CENT + FEE_BP)) or None
    return max(L, ceiling(m * CENT - unit, CENT - FEE_BP))


def risk(o, bound):
    """Возможное списание относительно сигнальной отметки"""
    if bound is None:
        return 0
    require(o["sent"] * (bound - o["limit"]) <= 0, "ухудшение лимита")
    return abs(o["sent"]) * max(0, cost(o, bound))


def item(row):
    """Стоимость включения и вес строки с известным модельным ответом"""
    q, p, s, fee = (row[k] for k in ("q", "price", "sent", "fee"))
    require(
        type(q) is int and min(s, 0) <= q <= max(s, 0) and type(fee) is int, "ответ"
    )
    if not q:
        require(p is None and fee == 0, "отказ")
        return None
    require(
        type(p) is int and p > 0 and fee == abs(q) * p * FEE_BP, "цена или комиссия"
    )
    return dict(u=risk(row, p), v=abs(q) * row["m"] * CENT)


def compatible(row, bound):
    if item(row) is None:
        return None
    return bound is not None and row["sent"] * (row["price"] - bound) <= 0
