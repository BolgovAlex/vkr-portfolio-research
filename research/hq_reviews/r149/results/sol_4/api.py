"""Граница независимого недоисполнения продаж при фиксированной цене"""

from fractions import Fraction as Q
from typing import NamedTuple


ARMS = {"J": "best", "K": "simple"}
ZERO, ONE = Q(0), Q(1)
KEEP = Q(3, 4)
NAME_CAP = Q(1, 10)
STOCK_CAP = Q(4, 5)
CAUSES = ("CASH", "D1", "D2", "NAME_LIMIT", "STOCK_LIMIT")


class Constraint(NamedTuple):
    name: str
    margin: Q
    erosion: Q


def _constraints(row, arm):
    """Каждый запас равен margin − x * erosion в своем худшем сочетании"""
    if not isinstance(arm, str) or arm not in ARMS:
        raise ValueError("Ожидается J или K")
    plans = row["plans"][0]
    if plans is None:
        return None

    from r149 import feed

    _, v = feed.rates(0)
    plan = plans[ARMS[arm]]
    q = (*plan["q"], ZERO)
    held = (*row["c"], row["e"])
    s = tuple(max(c - target, ZERO) for c, target in zip(held, q, strict=True))
    total = sum(s, ZERO)
    if total != plan["sells"]:
        raise ValueError("Не совпали запланированные продажи")

    y, cash, net = plan["stock"], plan["cash"], ONE - plan["cost"]
    # Все покупки исполнены, а продажи еще не доступны в день покупки
    common = [Constraint("CASH", plan["free"], ZERO)]
    for name, due, keep in (
        ("D1", row["due"], KEEP),
        ("D2", row["remaining"], KEEP * (ONE - v)),
    ):
        for position, sale in zip(q, s, strict=True):
            margin = cash + keep * (y - position) - due
            erosion = (ONE - v - keep) * total + keep * sale
            common.append(Constraint(name, margin, erosion))
    common.append(
        Constraint("STOCK_LIMIT", STOCK_CAP * net - y, (ONE - STOCK_CAP * v) * total)
    )

    independent = common.copy()
    proportional = common.copy()
    for position, sale in zip(q, s, strict=True):
        margin = NAME_CAP * net - position
        independent.append(Constraint("NAME_LIMIT", margin, (ONE - NAME_CAP * v) * sale))
        proportional.append(Constraint("NAME_LIMIT", margin, sale - NAME_CAP * v * total))
    return independent, proportional


def _threshold(constraints):
    if any(line.margin < 0 for line in constraints):
        return None
    roots = [
        (line.margin / line.erosion, line.name)
        for line in constraints
        if line.erosion > 0
    ]
    x = min([ONE, *(root for root, _ in roots)])
    at_boundary = {name for root, name in roots if root == x}
    return dict(x=x, binding=[name for name in CAUSES if name in at_boundary])


def tolerance(row, arm):
    """Максимальный x для каждой продажи и условия, ограничивающие его"""
    constraints = _constraints(row, arm)
    return None if constraints is None else _threshold(constraints[0])
