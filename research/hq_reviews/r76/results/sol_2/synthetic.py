"""Фиксированные вымышленные оценки для двух перестановок и граничных случаев."""

from fractions import Fraction

from adapter import DATES, MICRO, START_NAV


def request(schedule, regime="0"):
    nav = START_NAV
    rows = []
    for t, date in enumerate(DATES, start=1):
        price, earned, cost = (value * MICRO for value in schedule.get(t, (0, 0, 0)))
        nav += price + earned - cost
        rows.append({
            "date": date, "nav_micro": nav, "price_micro": price,
            "earned_micro": earned, "cost_micro": cost,
        })
    return {"op": "drawdown", "model": "H", "regime": regime, "complete": True, "rows": rows}


def pair():
    up_large, down_large = (24_750, 300, 50), (-25_300, 360, 60)
    up_small, down_small = (3_840, 180, 20), (-4_150, 180, 30)
    common = {20: (4_800, 230, 30), 25: (-90, 120, 30), 183: (-10_000, 0, 0)}
    a = common | {31: down_large, 65: up_large, 110: up_small, 224: down_small}
    b = common | {31: up_large, 65: down_large, 110: down_small, 224: up_small}
    return request(a), request(b, "1")


def zero_then_positive():
    return request({50: (-100_000, 0, 0), 90: (95_000, 0, 0)}, "2")


def terminal_loss_bounds(terminal, threshold_usd):
    """Доля сценариев со строгим превышением порога в USD от стартового NAV."""
    weights = (Fraction(1, 9), Fraction(4, 9), Fraction(4, 9))
    lower = sum(
        weight for value, weight in zip(terminal, weights, strict=True)
        if value is not None and START_NAV - value > threshold_usd * MICRO
    )
    unknown = sum(weight for value, weight in zip(terminal, weights) if value is None)
    return str(lower), str(lower + unknown)
