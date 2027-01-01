"""Денежный допуск на отрезке пяти зафиксированных правил"""

from math import fsum

from r158 import feed


def cash_upper(cash, need_y, need_z):
    """Правая граница отрезка с денежным допуском или None при пустом отрезке"""
    gap_y = fsum((need_y, -cash))
    gap_z = fsum((need_z, -cash))
    if gap_z < gap_y - feed.EPS:
        raise ValueError("Потребность в деньгах убывает на отрезке")
    if gap_y > feed.EPS:
        return None
    if gap_z <= feed.EPS:
        return 1.0
    return (feed.EPS - gap_y) / (gap_z - gap_y)


def joint_possible(row, upper):
    """Есть ли на денежном отрезке доля, допустимая для обоих прогнозов"""
    if upper is None:
        return False
    lo = max(row["spans"][m][0] for m in feed.MODELS)
    hi = max(row["spans"][m][1] for m in feed.MODELS)
    if upper >= hi:
        return True
    if upper < lo:
        return False
    # Внутри численной скобки проверяем прогноз на денежной границе
    return all(feed.gain(row["ratios"][m], upper) >= -feed.DELTA for m in feed.MODELS)


def liquidity(rows):
    """Числа нехваток и пустых пересечений на всем календаре"""
    before = dict.fromkeys(feed.RULES, 0)
    half_sales = dict.fromkeys(feed.RULES, 0)
    floor_short = no_solution = 0
    for row in rows:
        fee = row["t"]
        funds = {name: feed.funding(row, name) for name in feed.RULES}
        economical = feed.funding(dict(row, weights={"y": row["y"]}), "y")
        full = funds["full"]
        upper = cash_upper(
            economical["cash_before"],
            (1 + fee) * economical["buys"],
            (1 + fee) * full["buys"],
        )
        floor_short += upper is None
        no_solution += not joint_possible(row, upper)
        for name, book in funds.items():
            half = 0.5 * (1 - fee) * book["sales"]
            before[name] += book["gap"] > feed.EPS
            half_sales[name] += fsum((book["gap"], -half)) > feed.EPS
    return dict(floor_short=floor_short, no_solution=no_solution,
                before=before, half_sales=half_sales)
