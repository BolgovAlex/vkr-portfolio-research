"""Денежный учет одного независимого исполнения в режиме NEXT."""

from typing import NoReturn


CENT = 10_000
FEE = 3
BUY = CENT + FEE
SELL = CENT - FEE


def _reject(key, status="STOP") -> NoReturn:
    raise ValueError(f"{status} {key}")


def _mapping(value, key, fields=()) -> dict:
    if value is None:
        _reject(key, "UNKNOWN")
    if not isinstance(value, dict):
        _reject(key)
    for field in fields:
        if field not in value:
            _reject(f"{key}/{field}", "UNKNOWN")
    if fields and value.keys() != set(fields):
        _reject(key)
    return value


def _integer(value, key, minimum: int | None = 0) -> int:
    if value is None:
        _reject(key, "UNKNOWN")
    if type(value) is not int or (minimum is not None and value < minimum):
        _reject(key)
    return value


def _problem(problem):
    problem = _mapping(problem, "problem", ("nav", "opening", "rows"))
    opening = _integer(problem["opening"], "problem/opening")
    nav = _integer(problem["nav"], "problem/nav", 1)
    rows = _mapping(problem["rows"], "problem/rows")
    if not rows:
        _reject("problem/rows")
    stock = reserve = 0
    for issue, value in rows.items():
        if not isinstance(issue, str) or not issue:
            _reject(f"rows/{issue}")
        key = f"rows/{issue}"
        row = _mapping(value, key, ("old", "mark", "sent", "limit"))
        old = _integer(row["old"], f"{key}/old")
        mark = _integer(row["mark"], f"{key}/mark", 1)
        sent = _integer(row["sent"], f"{key}/sent", None)
        limit = row["limit"]
        if old + sent < 0:
            _reject(f"{key}/sent")
        if sent:
            _integer(limit, f"{key}/limit", 1)
            if (sent > 0 and limit < mark) or (sent < 0 and limit > mark):
                _reject(f"{key}/limit")
        elif limit is not None:
            _reject(f"{key}/limit")
        stock += old * mark * CENT
        if sent > 0:
            reserve += sent * limit * BUY
    if opening + stock != nav:
        _reject("problem/nav")
    if reserve > opening:
        _reject("problem/reserve")
    return opening, nav, rows


def _executions(rows, filled, prices):
    filled = _mapping(filled, "filled")
    prices = _mapping(prices, "prices")
    for issue in sorted(filled.keys() - rows.keys(), key=str):
        _reject(f"filled/{issue}")
    for issue in sorted(prices.keys() - filled.keys(), key=str):
        _reject(f"prices/{issue}")
    for issue in sorted(filled):
        quantity = _integer(filled[issue], f"filled/{issue}", None)
        sent = rows[issue]["sent"]
        if not quantity or not min(0, sent) <= quantity <= max(0, sent):
            _reject(f"filled/{issue}")
        price = _integer(prices.get(issue), f"prices/{issue}", 1)
        limit = rows[issue]["limit"]
        if (quantity > 0 and price > limit) or (quantity < 0 and price < limit):
            _reject(f"prices/{issue}")
    return filled, prices


def position(problem, filled, prices):
    """Вернуть стоимость и запасы для переданного частичного исполнения."""
    opening, before, rows = _problem(problem)
    filled, prices = _executions(rows, filled, prices)
    paid = sales = fee = slippage = 0
    for issue in sorted(filled):
        quantity = filled[issue]
        price = prices[issue]
        turnover = abs(quantity) * price
        fee += turnover * FEE
        slippage += quantity * (price - rows[issue]["mark"]) * CENT
        if quantity > 0:
            paid += turnover * BUY
        else:
            sales += turnover * SELL
    cash = opening - paid
    if cash < 0:
        _reject("cash")
    values = {issue: (row["old"] + filled.get(issue, 0)) * row["mark"] * CENT for issue, row in rows.items()}
    stock = sum(values.values())
    nav = cash + sales + stock
    if nav != before - fee - slippage:
        _reject("nav")
    s80 = 8 * nav - 10 * stock
    s10, issue = min((nav - 10 * value, issue) for issue, value in values.items())
    return dict(cash=cash, sales=sales, fee=fee, slippage=slippage, stock=stock,
                nav=nav, s80=s80, s10=s10, issue=issue)
