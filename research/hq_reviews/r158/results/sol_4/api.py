"""Проверка кассы и долей после общего неблагоприятного сдвига цены"""

from math import inf

from r136.results.sol_4.api import ISSUE_CAP, STOCK_CAP
from r158 import feed

RATES_BP = (0, 1, 10)


def _price_limit(order, tolerance=0.0):
    """Совместная верхняя граница сдвига в долях сигнальной цены"""
    capital = 1 - order.fee
    slope = order.execution_slope
    checks = ((1, order.stock), (STOCK_CAP, order.stock), (ISSUE_CAP, order.largest))
    margins = tuple(
        multiplier * capital - exposure + tolerance for multiplier, exposure in checks
    )
    if min(margins) < 0:
        return None
    if slope == 0:
        return inf
    return min(
        gap / (multiplier * slope)
        for gap, (multiplier, _) in zip(margins, checks, strict=True)
    )


def stress(rows):
    """Число нарушений и смен допуска на заданной сетке ценовых сдвигов"""
    result = {
        str(bp): {"failed": dict.fromkeys(feed.RULES, 0), "rescued": 0, "lost": 0}
        for bp in RATES_BP
    }
    for row in rows:
        if row["t"] != feed.RATE:
            raise ValueError("Комиссия пакета")
        packages = {name: feed.execution(row, name) for name in feed.RULES}
        limits = {name: _price_limit(order, feed.EPS) for name, order in packages.items()}
        active_pair = min(packages["joint"].turnover, packages["full"].turnover) > feed.EPS
        for bp in RATES_BP:
            counts = result[str(bp)]
            shift = bp / 10_000
            failed = {name: limit is None or shift > limit for name, limit in limits.items()}
            for name, violation in failed.items():
                counts["failed"][name] += int(violation)
            if active_pair:
                counts["rescued"] += int(failed["full"] and not failed["joint"])
                counts["lost"] += int(failed["joint"] and not failed["full"])
    return result
