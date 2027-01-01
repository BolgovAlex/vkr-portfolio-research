"""Оборот на зафиксированном отрезке R158"""

from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r158 import feed


BLOCKS = (6, 3, 12)


def _segment(row):
    """Проверить геометрию и вернуть оборот начала, добавку и исходные ограничения"""
    c, e, y, z = (row["c"], row["e"], row["y"], row["z"])
    t = row["t"]
    feed.require(t == feed.RATE, "Ставка")
    end_turn = feed.line.turnover(c, e, z)
    cap = 0.1 * (1 - t * end_turn)
    base = tuple(min(v, cap) for v in c)
    pos = fsum(max(v - b, 0) for v, b in zip(z, base, strict=True))
    neg = fsum(max(b - v, 0) for v, b in zip(z, base, strict=True))
    trim = fsum(v - b for v, b in zip(c, base, strict=True))
    stock = fsum(z)
    start_turn = feed.line.turnover(c, e, y)
    extra = 2 * min(pos, neg)
    feed.require(
        all(min(b, v) - feed.EPS <= w <= max(b, v) + feed.EPS
            for b, v, w in zip(base, z, y, strict=True))
        and abs(row["P"] - pos) <= feed.EPS
        and abs(row["N"] - neg) <= feed.EPS
        and abs(start_turn - (e + trim + abs(pos - neg))) <= feed.EPS
        and abs(end_turn - (start_turn + extra)) <= feed.EPS
        and abs(fsum(y) - stock) <= feed.EPS,
        "Геометрия отрезка",
    )
    return start_turn, extra, stock, e + trim


def _limits_failed(order):
    after = 1 - order.fee
    return order.stock > 0.8 * after + feed.EPS or order.largest > 0.1 * after + feed.EPS


def turnover(rows):
    """Вернуть счетчики и прямые парные интервалы по всем пробам R158"""
    counts = dict(optional=0, floor=0, boosted=0, above_half=0, limits_failed=0)
    differences = {control: [] for control in feed.CONTROLS}
    for row in rows:
        turn, lambdas = row["turn"], row["lambdas"]
        start, extra, stock, minimum_sales = _segment(row)
        for name in feed.RULES:
            order = feed.execution(row, name)
            lam = lambdas[name]
            expected = feed.line.blend(row["y"], row["z"], lam)
            feed.require(
                all(abs(w - v) <= feed.EPS
                    for w, v in zip(row["weights"][name], expected, strict=True))
                and abs(order.turnover - turn[name]) <= feed.EPS
                and abs(order.turnover - (start + lam * extra)) <= feed.EPS
                and abs(order.stock - stock) <= feed.EPS
                and order.sales >= minimum_sales - feed.EPS
                and order.stock + order.fee <= 1 + feed.EPS,
                "Пакет, выходы или капитал",
            )
            failed = _limits_failed(order)
            if name == "joint":
                counts["limits_failed"] += failed
            else:
                feed.require(not failed, "Лимит контрольного пакета после комиссии")

        optional = turn["full"] - start > feed.EPS
        counts["optional"] += optional
        counts["floor"] += optional and lambdas["joint"] == 0
        counts["boosted"] += turn["joint"] - turn["hist"] > feed.EPS
        counts["above_half"] += turn["joint"] - turn["half"] > feed.EPS
        for control in feed.CONTROLS:
            differences[control].append(turn["joint"] - turn[control])

    counts["effects"] = {
        control: {str(block): feed.interval(values, block) for block in BLOCKS}
        for control, values in differences.items()
    }
    return counts
