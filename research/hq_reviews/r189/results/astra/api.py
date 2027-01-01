"""Знаковая конечная потеря на равновесных окнах M03 R2"""

from datetime import date
from decimal import Decimal as D, DecimalException, localcontext

from r189 import feed


def _losses(rows, windows):
    if len(rows) != 503 or len(windows) != 13 or rows[0]["book"] not in feed.BOOKS:
        raise ValueError("STOP panel")
    book = rows[0]["book"]
    dates = []
    points = []
    for i, row in enumerate(rows):
        try:
            day = date.fromisoformat(row["date"])
            nav = row["nav_usd"]
            parts = (row["cash_usd"], row["pending_usd"], row["rights_usd"], row["equity_usd"])
            if (
                row["book"] != book
                or (dates and day <= dates[-1])
                or not nav.is_finite()
                or nav <= 0
                or sum(parts) != nav
            ):
                raise ValueError
            dates.append(day)
            if row["point"] is not None:
                points.append(row["point"])
        except (ValueError, KeyError, TypeError, AttributeError, DecimalException):
            raise ValueError(f"STOP {book} row {i}") from None
    if points != list(range(25)) or rows[1]["point"] != 0 or rows[-1]["point"] != 24:
        raise ValueError(f"STOP {book} calendar")

    losses = {}
    for i, w in enumerate(windows):
        try:
            segment = feed.section(rows, w)
            if w["window"] != i or (dates[w["hi"]] - dates[w["lo"]]).days != w["days"]:
                raise ValueError
            # Начальный NAV уже учитывает операции своей даты
            start = segment[0]["nav_usd"]
            losses[i] = 100 * (start - segment[-1]["nav_usd"]) / start
        except (ValueError, KeyError, IndexError, TypeError, DecimalException):
            raise ValueError(f"STOP {book} window {i}") from None
    return losses


def _risk(losses):
    """Потери в процентах по номерам окон, левый квантиль и среднее хвоста"""
    order = sorted(losses, key=lambda i: (-losses[i], i))
    n = len(order)
    if not n:
        raise ValueError("STOP empty")
    # Хвост содержит n единиц массы, окно дает 20, при остатке 0 VaR идет за хвостом
    whole, rest = divmod(n, 20)
    var = losses[order[whole]]
    es = (20 * sum(losses[i] for i in order[:whole]) + rest * var) / n
    return order, var, es


def _number(x):
    return format(x, ".12f")


def _frequencies(losses):
    positive = sum(x > 0 for x in losses.values())
    over = sum(x > 25 for x in losses.values())
    return {
        "count": len(losses),
        "positive_count": positive,
        "positive_pct": _number(D(100) * positive / len(losses)),
        "over25_count": over,
        "over25_pct": _number(D(100) * over / len(losses)),
    }


def _sample(losses):
    order, var, es = _risk(losses)
    first = order[0]
    n = len(order)
    ties = sum(x == losses[first] for x in losses.values())
    remaining = {i: x for i, x in losses.items() if i != first}
    rest_order, rest_var, rest_es = _risk(remaining)
    return {
        **_frequencies(losses),
        "order_worst_first": order,
        "worst_window": first,
        "worst_count": ties,
        "worst_mass_pct": _number(D(100) * ties / n),
        "first_tail_share_pct": _number(D(100) * min(n, 20) / n),
        "first_contribution_pp": _number(losses[first] * min(n, 20) / n),
        "var95_pct": _number(var),
        "es95_pct": _number(es),
        "without_one": {
            **_frequencies(remaining),
            "worst_window": rest_order[0],
            "var95_pct": _number(rest_var),
            "es95_pct": _number(rest_es),
            "var_drop_pp": _number(var - rest_var),
            "es_drop_pp": _number(es - rest_es),
        },
    }


def tail(rows, windows):
    """Один путь, все 13 стартов и отдельно два граничных"""
    with localcontext() as ctx:
        ctx.prec = 70
        try:
            losses = _losses(rows, windows)
        except (KeyError, TypeError, IndexError):
            raise ValueError("STOP input") from None
        boundary = _sample({i: losses[i] for i in (0, 12)})
        return {
            "book": rows[0]["book"],
            "losses_pct": [_number(x) for x in losses.values()],
            **_sample(losses),
            **{"boundary_" + key: value for key, value in boundary.items()},
            "adaptive_var": "UNKNOWN",
        }


def study():
    paths, windows = feed.paths(), feed.windows()
    return {book: tail(paths[book], windows) for book in feed.BOOKS}
