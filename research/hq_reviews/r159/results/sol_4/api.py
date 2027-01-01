"""Проскальзывание на общем календаре с фиксированными пакетами R159"""

from math import fsum

from r136.results.sol_4.api import ISSUE_CAP, STOCK_CAP
from r159 import feed

LOW = 1 / 10_000
HIGH = 10 / 10_000
HIGH_MONTHS = 27
MIN_SUPPORT = 5


def _violates(order, shift):
    capital = 1 - order.fee - shift * order.execution_slope
    stock = order.stock
    largest = order.largest
    return max(
        stock - capital,
        stock - STOCK_CAP * capital,
        largest - ISSUE_CAP * capital,
    ) > feed.EPS


def _loss_range(slope_diffs):
    total = LOW * fsum(slope_diffs)
    increments = sorted((HIGH - LOW) * diff for diff in slope_diffs)
    low = increments[:HIGH_MONTHS]
    high = increments[-HIGH_MONTHS:]
    rest = increments[HIGH_MONTHS:-HIGH_MONTHS]
    # Из известной нулевой суммы можно восстановить вклад оставшихся месяцев
    safe = all(
        sum(abs(x) > feed.EPS for x in group) >= MIN_SUPPORT
        for group in (low, high, rest)
    )
    n = len(slope_diffs)
    return (total + fsum(low)) / n, (total + fsum(high)) / n, safe


def _analyse(rows):
    if len(rows) != len(feed.DAYS) - 1:
        raise ValueError("Охват календаря")
    failed = {rate: dict.fromkeys(feed.RULES, 0) for rate in ("1", "10")}
    slope_diffs = []
    turnover_diffs = []
    jumps = []
    for row in rows:
        if row["t"] != feed.RATE:
            raise ValueError("Комиссия пакета")
        packages = {name: feed.execution(row, name) for name in feed.RULES}
        if any(_violates(order, 0) for order in packages.values()):
            raise ValueError("Лимиты после комиссии")

        joint, fixed = packages["joint"], packages["fixed"]
        slope = joint.execution_slope - fixed.execution_slope
        turn = joint.turnover - fixed.turnover
        if abs(joint.stock - fixed.stock) > feed.EPS or abs(slope - turn) > feed.EPS:
            raise ValueError("Разность чувствительности и оборота")
        slope_diffs.append(slope)
        turnover_diffs.append(turn)

        contrasts = []
        for rate, shift in (("1", LOW), ("10", HIGH)):
            flags = {name: int(_violates(order, shift)) for name, order in packages.items()}
            for name, violation in flags.items():
                failed[rate][name] += violation
            contrasts.append(flags["joint"] - flags["fixed"])
        jumps.append(contrasts[1] - contrasts[0])

    if max(abs(fsum(slope_diffs)), abs(fsum(turnover_diffs))) > feed.EPS:
        raise ValueError("Суммарный оборот или чувствительность")
    loss_min, loss_max, safe = _loss_range(slope_diffs)
    jumps.sort()
    base = failed["1"]["joint"] - failed["1"]["fixed"]
    return dict(
        **failed,
        loss_min=loss_min,
        loss_max=loss_max,
        count_min=base + sum(jumps[:HIGH_MONTHS]),
        count_max=base + sum(jumps[-HIGH_MONTHS:]),
    ), safe


def slippage(rows):
    """Счетчики постоянных ставок и достижимые границы парных разностей"""
    result, _ = _analyse(rows)
    return result
