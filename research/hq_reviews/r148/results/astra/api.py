"""Доступный номинал при потолке уже выбранного плана"""

from fractions import Fraction as Q


def certificate(row, pct) -> dict:
    """A, B и G в долях входящего счета при комиссии 10 б.п. на сторону"""
    if type(pct) is not int or pct not in (0, 50, 100):
        raise ValueError("Доступность выручки")
    pair = row["plans"][pct]
    if pair is None:
        return dict(status="STOP", capacity=None, retained=None, spendable=None)
    h = pair["best"]["high"]
    a, c = row["a"], row["c"]
    capacity = sum((min(x, h) for x in a), Q(0))
    retained = sum((min(x, old, h) for x, old in zip(a, c, strict=True)), Q(0))
    old_stock = sum(c, Q(0)) + row["e"]
    r = Q(pct, 100) * Q(999, 1000)
    # После удержания B можно оплатить покупки из кассы и доли чистых продаж
    available = 1 - old_stock + r * (old_stock - retained)
    spendable = min(capacity, retained + available / Q(1001, 1000))
    return dict(status="OK", capacity=capacity, retained=retained, spendable=spendable)
