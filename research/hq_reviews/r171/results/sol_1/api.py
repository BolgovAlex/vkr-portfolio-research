"""Точный подсчет допустимых порядков на малых этапах"""

from math import factorial
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r171 import feed


MAX_ORDERS = 12
STATUS_FIELDS = {status: status.lower() for status in feed.STATES}


def _permutations(stage):
    """Посчитать все способы дойти до полной маски через допустимые префиксы"""
    if not stage.safe(0):
        return 0
    full = stage.full
    if full == 0:
        return 1
    if not stage.safe(full):
        return 0

    ways = [0] * (full + 1)
    ways[0] = 1
    for mask in range(1, full + 1):
        predecessors = mask
        count = 0
        while predecessors:
            bit = predecessors & -predecessors
            count += ways[mask ^ bit]
            predecessors ^= bit
        if count and (mask == full or stage.safe(mask)):
            ways[mask] = count
    return ways[full]


def _count_small(book, paths, index, plan, n, totals):
    stage = feed.Stage(book, paths, index)
    valid = _permutations(stage)
    total = factorial(n)

    simple_ok = all(stage.safe((1 << length) - 1) for length in range(n + 1))
    feed.require(simple_ok == (plan["first_bad"] is None), "Простой порядок этапа")
    feed.require(
        0 <= valid <= total
        and (not simple_ok or valid > 0)
        and (valid != total or simple_ok)
        and (plan["status"] != "STOP" or valid == 0)
        and (plan["status"] not in ("BASE", "ROUTE") or valid > 0),
        "Подсчет допустимых порядков",
    )
    if valid == 0:
        totals["none"] += 1
    elif valid == total:
        totals["all"] += 1
    else:
        totals["some"] += 1
        totals["unique"] += valid == 1
        totals["less_half"] += 2 * valid < total
        totals["rescued"] += not simple_ok
    return valid > 0


def count_orders(rows):
    """Сохранить заданные статусы и свести точные счетчики для двух этапов"""
    result = {
        name: dict(
            active=0, base=0, route=0, stop=0, unknown=0,
            small=0, large=0, none=0, some=0, all=0,
            unique=0, less_half=0, rescued=0, two_phase_ok=0,
        )
        for name in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        paths = row["paths"]
        for name, totals in result.items():
            book = row["books"][name]
            route = book["route"]
            totals["active"] += 1
            totals[STATUS_FIELDS[route["status"]]] += 1
            possible = 0
            for index, plan in enumerate(route["legs"]):
                _, change = feed.parts(book, index)
                n = sum(value > 0 for value in change)
                if n > MAX_ORDERS:
                    totals["large"] += 1
                    continue
                totals["small"] += 1
                possible += _count_small(book, paths, index, plan, n, totals)
            totals["two_phase_ok"] += possible == 2
    return result
