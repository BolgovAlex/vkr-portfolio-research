"""R205. Границы цены до исполнения и отдельные сохраненные ответы"""

from fractions import Fraction
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
USD, CENT, FEE_BP = 1_000_000, 10_000, 3
BOOKS = ("H", "B", "M")
BUDGETS = (0, 10, 25, 50, 100, 250, 500)
FIRST_SCENARIO = "2020-06-12"
INPUTS = tuple(
    f"research/hq_reviews/r203/shared/{s}.json" for s in ("plans", "replies")
)


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def plans():
    return json.loads((HERE / "shared/plans.json").read_text(encoding="utf-8"))


def replies():
    return json.loads((HERE / "shared/replies.json").read_text(encoding="utf-8"))


def ceiling(x, y):
    return -(-x // y)


def boundary(o, b):
    """Центы за акцию, None если нет допустимой положительной цены покупки"""
    require(type(b) is int and 0 <= b <= 10000, "бюджет")
    m, L, s = (o[k] for k in ("m", "limit", "sent"))
    require(
        all(type(v) is int for v in (m, L, s)) and min(m, L) > 0 and s != 0, "заявка"
    )
    if s > 0:
        cap = min(L, (10000 + b) * m // (10000 + FEE_BP))
        return cap or None
    return max(L, ceiling((10000 - b) * m, 10000 - FEE_BP))


def cost(o, price):
    """Миллионные доли USD на одну исполненную акцию, плюс означает расход"""
    require(type(price) is int and price > 0 and o["sent"] != 0, "цена")
    direction = 1 if o["sent"] > 0 else -1
    return direction * (price - o["m"]) * CENT + price * FEE_BP


def rate(o, price):
    return Fraction(cost(o, price), o["m"])


def reserve(o, price):
    return 0 if price is None else max(o["sent"], 0) * price * (CENT + FEE_BP)


def combine(p, r):
    require(p["id"] == r["id"] and p["signal"] < r["execution"], "порядок")
    require(p["orders"].keys() == r["fills"].keys(), "состав ответа")
    return dict(**p, execution=r["execution"], fills=r["fills"])


def cases():
    ps, rs = plans(), replies()
    require(len(ps) == 36 and ps.keys() == rs.keys(), "состав пакетов")
    for k in sorted(ps):
        yield combine(ps[k], rs[k])


def lines(c):
    for k, o in sorted(c["orders"].items()):
        yield dict(security=k, **o, **c["fills"][k])
