"""Разность V минус E при фиксированных долях после оплаты сделок"""

from math import fsum, log, log1p


BASE = (10, 0)
FEE_GRID = tuple((fee, 0) for fee in (0, 3, 5, 10, 25, 50))
SLIP_GRID = tuple((10, slip) for slip in (0, 1, 10, 100))
GRID = FEE_GRID + SLIP_GRID[1:]


def _points(feed, row, fee_bp, slip_bp):
    return {
        label: feed.point(row["c"], row["e"], row["w"][label], fee_bp, slip_bp)
        for label in ("V", "E")
    }


def _components(points):
    v, e = (points[k] for k in ("V", "E"))
    buys = v["buys"] - e["buys"]
    sales = v["sales"] - e["sales"]
    return dict(
        buys=buys,
        sales=sales,
        turnover=buys + sales,
        commission=v["commission"] - e["commission"],
        slippage=v["slippage"] - e["slippage"],
        cost=log(v["A"]) - log(e["A"]),
    )


def friction(rows, fee_bp, slip_bp):
    """Три средние разности в исходных долях по всем переходам"""
    from r153 import feed

    if not rows:
        raise ValueError("Нет месячных переходов")
    gross, cost, turnover = [], [], []
    for row in rows:
        trade = _components(_points(feed, row, fee_bp, slip_bp))
        gross.append(log1p(row["y"]["V"]) - log1p(row["y"]["E"]))
        cost.append(trade["cost"])
        turnover.append(trade["turnover"])
    n = len(rows)
    return dict(mean=fsum(g + c for g, c in zip(gross, cost, strict=True)) / n,
                cost=fsum(cost) / n, turnover=fsum(turnover) / n)
