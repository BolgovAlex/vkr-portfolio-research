"""Денежная доступность пакетов и общего оборота без выручки"""

from math import fsum

from r159 import feed


def cash_ceiling(row, joint):
    """Правая граница допустимых долей или None при отсутствии пакета"""
    d, alpha = row["d"], row["alpha"]
    if d == 0:
        return None if joint["gap"] > feed.EPS else alpha
    if not d > feed.EPS or not 0 <= alpha <= 1:
        raise ValueError("Нарушена переменная часть оборота или граница доли")

    economical = feed.funding(dict(row, weights={"y": row["y"]}), "y")
    fee = row["t"]
    headroom = fsum((economical["cash_before"], -(1 + fee) * economical["buys"], feed.EPS))
    if headroom < 0:
        return None
    return min(1.0, headroom / ((1 + fee) * d / 2))


def settlement(rows):
    """Сводка допусков пакетов и проверка оборота на доступном подмножестве"""
    before = dict.fromkeys(feed.RULES, 0)
    half_sales = dict.fromkeys(feed.RULES, 0)
    empty = only_joint = only_fixed = 0
    excess = []
    for row in rows:
        funds = {name: feed.funding(row, name) for name in feed.RULES}
        for name, book in funds.items():
            before[name] += book["gap"] > feed.EPS
            half = 0.5 * (1 - row["t"]) * book["sales"]
            half_sales[name] += fsum((book["gap"], -half)) > feed.EPS

        joint_short = funds["joint"]["gap"] > feed.EPS
        fixed_short = funds["fixed"]["gap"] > feed.EPS
        only_joint += joint_short and not fixed_short
        only_fixed += fixed_short and not joint_short

        upper = cash_ceiling(row, funds["joint"])
        if upper is None:
            empty += 1
        else:
            excess.append(row["d"] * (row["alpha"] - upper))

    return dict(before=before, half_sales=half_sales, empty=empty,
                only_joint=only_joint, only_fixed=only_fixed,
                subset_feasible=fsum(excess) <= feed.EPS)
