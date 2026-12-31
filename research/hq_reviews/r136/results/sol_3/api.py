"""Деньги до покупки в долях входящего счета H"""

from math import fsum


TOL = 1e-10


def funding(s, name):
    """Баланс пакета и минимальная доступная доля чистой выручки"""
    current, exit_weight, fee = s["c"], s["e"], s["t"]
    changes = tuple(w - c for w, c in zip(s["weights"][name], current, strict=True))
    buys = fsum(max(change, 0.0) for change in changes)
    sales = fsum((exit_weight, *(max(-change, 0.0) for change in changes)))
    cash_before = fsum((1.0, -exit_weight, *(-c for c in current)))
    need = (1.0 + fee) * buys
    net_sales = (1.0 - fee) * sales
    cash_after = fsum((cash_before, net_sales, -need))
    gap = max(0.0, fsum((need, -cash_before)))
    if gap == 0.0:
        required = 0.0
    elif net_sales > 0.0 and gap <= net_sales + TOL:
        required = min(1.0, gap / net_sales)
    else:
        required = None
    return dict(buys=buys, sales=sales, cash_before=cash_before,
                cash_after=cash_after, gap=gap, required=required)


def deficit_bounds(s):
    """Нижняя граница при подвижном потолке и точный минимум при общем u"""
    current, exit_weight, fee = s["c"], s["e"], s["t"]
    investment = fsum(s["z"])
    turnover_floor = fsum((exit_weight, abs(investment - fsum(current))))
    cap_upper = 0.1 * (1.0 - fee * turnover_floor)
    cash_before = fsum((1.0, -exit_weight, *(-c for c in current)))
    gaps = []
    for cap in (cap_upper, s["u"]):
        retained = fsum(min(c, cap) for c in current)
        buy_floor = max(0.0, investment - retained)
        gaps.append(max(0.0, fsum(((1.0 + fee) * buy_floor, -cash_before))))
    return dict(universal=gaps[0], common_cap=gaps[1])
