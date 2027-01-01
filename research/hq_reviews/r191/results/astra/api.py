"""Внешний выбор доли по опубликованным годовым исходам R19"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as F

from r191 import feed


def _returns(rows):
    if not isinstance(rows, (tuple, list)) or len(rows) != 3 or not all(
        isinstance(row, dict) for row in rows
    ):
        raise ValueError("STOP rows")
    book = rows[0].get("book")
    values = []
    for i, row in enumerate(rows):
        if (
            row.get("version") != "R19"
            or book not in feed.BOOKS
            or row.get("book") != book
            or type(row.get("regime")) is not int
            or row["regime"] != i
            or not isinstance(row.get("weight"), F)
            or row["weight"] != feed.WEIGHTS[i]
            or "nav_usd" not in row
        ):
            raise ValueError("STOP key")
        nav = row["nav_usd"]
        if row.get("status") == "UNKNOWN" and nav is None:
            continue
        if row.get("status") != "PASS" or not isinstance(nav, D) or not nav.is_finite() or nav <= 0:
            raise ValueError("STOP outcome")
        values.append(F(nav) / F(feed.CASH) - 1)
    return tuple(values) if len(values) == 3 else None


def _dec(x):
    return D(x.numerator) / D(x.denominator)


def _fmt(x):
    return format(x, ".18f")


def _mean(values):
    return sum((p * v for p, v in zip(feed.WEIGHTS, values)), F(0))


def _growth(returns, x):
    return sum(
        (_dec(p) * (1 - x + x * _dec(1 + r)).ln() for p, r in zip(feed.WEIGHTS, returns)),
        D(0),
    )


def _optimum(returns, mean, slope_one):
    if mean <= 0:
        return D(0)
    if slope_one >= 0:
        return D(1)

    # После умножения производной на три положительных знаменателя
    # остается mean + b x + c x², нужен корень с отрицательной производной
    b = mean * sum(returns) - _mean(r * r for r in returns)
    c = returns[0] * returns[1] * returns[2]
    root = _dec(b * b - 4 * mean * c).sqrt()
    if b <= 0:
        return 2 * _dec(mean) / (root - _dec(b))
    return (-_dec(b) - root) / (2 * _dec(c))


def kelly(rows):
    """Доля книги при денежной альтернативе без дохода, прочие пороги в долях"""
    returns = _returns(rows)
    if returns is None:
        return {
            "status": "UNKNOWN",
            "mean_return": None,
            "slope_one": None,
            "log_full_bp": None,
            "optimal_x": None,
            "optimal_log_bp": None,
            "unique": None,
            "levels_bp": None,
            "cash_thresholds": None,
        }
    mean = _mean(returns)
    slope = _mean(r / (1 + r) for r in returns)
    with localcontext() as ctx:
        ctx.prec = 80
        x = _optimum(returns, mean, slope)
        full = _growth(returns, D(1))
        levels = {
            "0": _fmt(D(0)),
            "1/4": _fmt(10000 * _growth(returns, D("0.25"))),
            "1/2": _fmt(10000 * _growth(returns, D("0.5"))),
            "1": _fmt(10000 * full),
        }
        return {
            "status": "PASS",
            "mean_return": _fmt(_dec(mean)),
            "slope_one": _fmt(_dec(slope)),
            "log_full_bp": levels["1"],
            "optimal_x": _fmt(x),
            "optimal_log_bp": _fmt(10000 * _growth(returns, x)),
            "unique": any(returns),
            "levels_bp": levels,
            "cash_thresholds": {
                "entry": _fmt(_dec(mean)),
                "full_tie": _fmt(full.exp() - 1),
                "full_optimum": _fmt(_dec(slope / (1 - slope))),
            },
        }


def _cash_unique(h, b):
    if max(_mean(h), _mean(b)) > 0:
        return False
    # При неположительных средних равенство с деньгами требует
    # нулевого результата смеси в каждом режиме положительной массы
    for u, v in zip(h, b):
        if u != v:
            x = u / (u - v)
            return not (0 <= x <= 1 and all((1 - x) * a + x * z == 0 for a, z in zip(h, b)))
    return any(h)


def _pair(h, b):
    if h is None or b is None:
        return {
            "status": "UNKNOWN",
            "min_b_minus_h_usd": None,
            "log_gap_bp": None,
            "cash_unique": None,
        }
    with localcontext() as ctx:
        ctx.prec = 80
        minimum = min(v - u for u, v in zip(h, b)) * F(feed.CASH)
        gap = _growth(b, D(1)) - _growth(h, D(1))
        return {
            "status": "PASS",
            "min_b_minus_h_usd": _fmt(_dec(minimum)),
            "log_gap_bp": _fmt(10000 * gap),
            "cash_unique": _cash_unique(h, b),
        }


def study():
    books = feed.books("R19")
    result = {book: kelly(books[book]) for book in feed.BOOKS}
    result["pair"] = _pair(_returns(books["H"]), _returns(books["B"]))
    return result
