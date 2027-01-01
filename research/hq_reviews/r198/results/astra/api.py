"""Вклад подтвержденных сделок в закрытый шаг TEST относительно HOLD"""

from fractions import Fraction as Q
from math import ceil, floor, gcd

from r198 import feed


def _side(s, trades):
    """Номинал по сигналу, его переоценка и минимум оценки по одному центу"""
    mark, change, minimum = 0, 0, 0
    for name, line in trades.items():
        units = abs(line["qty"]) * feed.CENT
        price = s["marks"][name]
        mark += units * price
        change += units * (s["next"]["marks"][name] - price)
        minimum += units
    return mark, change, minimum


def _limit(rate, slope, net, low, step, high=None):
    """Где net + slope × (новая ставка − rate) неотрицательно"""
    result = {"low": feed.ratio(low)}
    if high is not None:
        result["high"] = feed.ratio(high)
    if not slope:
        return {
            **result,
            "relation": "CONSTANT",
            "threshold": None,
            "reason": "равные номиналы",
            "scope": "ALL" if net >= 0 else "NONE",
        }
    threshold = rate - Q(net) / slope
    if slope > 0:
        relation = "GE"
        all_ok = threshold <= low
        impossible = high is not None and threshold > high
        ticks = ceil((threshold - rate) / step)
    else:
        relation = "LE"
        all_ok = high is not None and threshold >= high
        impossible = threshold < low
        ticks = floor((threshold - rate) / step)
    return {
        **result,
        "relation": relation,
        "threshold": feed.ratio(threshold),
        "scope": "ALL" if all_ok else "NONE" if impossible else "PART",
        "step": feed.ratio(step),
        "ticks": ticks,
    }


def rotation(s) -> dict:
    """Изменение капитала DONE минус HOLD, деньги в миллионных USD"""
    try:
        feed.validate(s)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return {"status": "UNKNOWN", "reason": reason}
        raise ValueError("STOP") from None

    bought, buy_gain, buy_min = _side(s, s["buys"])
    sold, sale_gain, sale_min = _side(s, s["sales"])
    trades = feed.trades(s, "DONE")
    fee = sum(t["fee"] for t in trades.values())
    slippage = sum(
        t["qty"] * (t["price"] - s["marks"][name]) * feed.CENT
        for name, t in trades.items()
    )
    cost = slippage + fee
    gross = buy_gain - sale_gain
    net = gross - cost
    # Сверка через итоговую оценку разности количеств и чистые суммы исполнений
    direct = sum(
        t["qty"] * s["next"]["marks"][name] * feed.CENT + t["net"]
        for name, t in trades.items()
    )
    feed.require(net == direct, "денежное равенство")

    turnover = bought + sold
    exposure = bought - sold
    move = Q(buy_gain + sale_gain, turnover) if turnover else None
    common = exposure * move if move is not None else Q(0)
    selection = Q(0)
    spread = spread_limit = move_limit = None
    reasons = {}
    if move is not None and bought and sold:
        spread = Q(buy_gain, bought) - Q(sale_gain, sold)
        weight = Q(2 * bought * sold, turnover)
        selection = weight * spread
        # Доходности сторон ограничены снизу ценой в один цент
        buy_floor = Q(buy_min, bought) - 1
        sale_floor = Q(sale_min, sold) - 1
        spread_limit = _limit(
            spread, weight, net,
            (buy_floor - move) * turnover / sold,
            Q(feed.CENT * turnover, bought * sold),
            (move - sale_floor) * turnover / bought,
        )
        move_floor = max(
            buy_floor - spread * sold / turnover,
            sale_floor + spread * bought / turnover,
        )
    else:
        reasons["spread"] = reasons["spread_limit"] = "нужны обе стороны"
        move_floor = Q(buy_min + sale_min, turnover) - 1 if turnover else None
    if move is not None:
        step = Q(feed.CENT, gcd(bought, sold))
        move_limit = _limit(move, exposure, net, move_floor, step)
    else:
        reasons["move"] = reasons["move_limit"] = "нет оборота"
    if not bought:
        reasons["buy_return"] = "нет покупок"
    if not sold:
        reasons["sell_return"] = "нет продаж"
    feed.require(common + selection == gross, "разложение")
    return {
        "status": "PASS",
        "bought": bought,
        "sold": sold,
        "fee": fee,
        "slippage": slippage,
        "cost": cost,
        "gross": gross,
        "net": net,
        "common": feed.ratio(common),
        "selection": feed.ratio(selection),
        "buy_return": feed.ratio(Q(buy_gain, bought)) if bought else None,
        "sell_return": feed.ratio(Q(sale_gain, sold)) if sold else None,
        "move": feed.ratio(move) if move is not None else None,
        "spread": feed.ratio(spread) if spread is not None else None,
        "move_limit": move_limit,
        "spread_limit": spread_limit,
        "reasons": reasons,
    }


def _contrast(left, right):
    delta = {k: left[k] - right[k] for k in ("bought", "sold", "cost", "gross", "net")}
    for k in ("common", "selection"):
        delta[k] = feed.ratio(Q(left[k]) - Q(right[k]))
    return delta


def study():
    cases = {key: rotation(s) for key, s in feed.cases()}
    feed.require(all(v["status"] == "PASS" for v in cases.values()), "нет входа", "UNKNOWN")
    summary = {
        "above": sum(v["net"] > 0 for v in cases.values()),
        "below": sum(v["net"] < 0 for v in cases.values()),
        "equal": sum(v["net"] == 0 for v in cases.values()),
        "full": {
            "B-" + model: _contrast(cases["B/full"], cases[model + "/full"])
            for model in ("H", "M")
        },
    }
    return {"cases": cases, "summary": summary}
