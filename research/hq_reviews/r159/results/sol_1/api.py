"""Бюджет оборота и прогнозные ограничения на отрезках R159"""

from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r159 import feed


CONTROLS = ("fixed", "past")
FORECAST_TOL = 1e-14


def _orders(row, fixed_share, past_share):
    """Проверить доли, пакеты, капитал и послекомиссионные лимиты"""
    d = 2 * min(row["P"], row["N"])
    feed.require(row["d"] == (d if d > feed.EPS else 0) and row["t"] == feed.RATE, "Отрезок")
    alpha = row["alpha"]
    expected = {"joint": alpha, "fixed": fixed_share, "past": past_share}
    stock = fsum(row["z"])
    feed.require(abs(stock - fsum(row["y"])) <= feed.EPS, "Стоимость акций на концах")
    orders = {}
    for name in feed.RULES:
        lam = row["lambdas"][name]
        target = expected[name] if row["d"] else alpha
        feed.require(abs(lam - target) <= feed.EPS, "Доля перехода или хронология")
        weights = feed.prior.line.blend(row["y"], row["z"], lam)
        feed.require(
            all(abs(w - v) <= feed.EPS for w, v in zip(weights, row["weights"][name], strict=True)),
            "Пакет вне отрезка",
        )
        order = feed.execution(row, name)
        after = 1 - order.fee
        feed.require(
            abs(order.stock - stock) <= feed.EPS
            and abs(order.turnover - row["turn"][name]) <= feed.EPS
            and order.sales >= row["e"] - feed.EPS
            and after > 0
            and order.stock <= 0.8 * after + feed.EPS
            and order.largest <= 0.1 * after + feed.EPS,
            "Оборот, выходы или лимиты после комиссии",
        )
        orders[name] = order
    return orders


def timing(rows):
    """Проверить бюджет и вернуть счетчики и прямые интервалы joint минус past"""
    rows = tuple(rows)
    available = tuple(row["d"] for row in rows)
    spent = tuple(row["d"] * row["alpha"] for row in rows)
    fixed_share = feed.share(fsum(available), fsum(spent))
    more = dict.fromkeys(CONTROLS, 0)
    less = dict.fromkeys(CONTROLS, 0)
    violations = dict.fromkeys(feed.RULES, 0)
    past_differences = []
    fixed_differences = []

    for index, row in enumerate(rows):
        past_share = feed.share(fsum(available[:index]), fsum(spent[:index]))
        orders = _orders(row, fixed_share, past_share)
        joint = orders["joint"]
        for name in CONTROLS:
            order = orders[name]
            delta = row["turn"]["joint"] - row["turn"][name]
            buys = joint.buys - order.buys
            sales = joint.sales - order.sales
            fee = joint.fee - order.fee
            target = row["d"] * (row["alpha"] - row["lambdas"][name])
            feed.require(
                abs(delta - target) <= feed.EPS
                and abs(buys - delta / 2) <= feed.EPS
                and abs(sales - delta / 2) <= feed.EPS,
                "Разложение оборота на покупки и продажи",
            )
            more[name] += delta > feed.EPS
            less[name] += delta < -feed.EPS
            if name == "fixed":
                fixed_differences.append((delta, buys, sales, fee))
            else:
                past_differences.append(delta)

        for name in feed.RULES:
            lam = row["lambdas"][name]
            failed = any(
                feed.prior.gain(row["ratios"][model], lam) < -feed.DELTA - FORECAST_TOL
                for model in feed.prior.MODELS
            )
            feed.require(not failed or lam < row["alpha"], "Нарушение при допустимой доле")
            violations[name] += failed

    feed.require(
        all(abs(fsum(deltas)) <= feed.EPS for deltas in zip(*fixed_differences, strict=True)),
        "Суммарные оборот, покупки, продажи или комиссия fixed",
    )
    return {
        "active": sum(d > 0 for d in available),
        "more": more,
        "less": less,
        "violations": violations,
        "past_effect": {str(block): feed.interval(past_differences, block) for block in feed.BLOCKS},
    }
