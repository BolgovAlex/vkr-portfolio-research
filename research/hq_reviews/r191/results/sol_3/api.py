"""Внешний денежный запас для неизмененных исходов R19"""

from decimal import Decimal, DecimalException, localcontext
from fractions import Fraction
from math import ceil

from r191 import feed

CASH = Fraction(feed.CASH)
LIMIT = Fraction(1, 4)
CENT = Fraction(1, 100)
RESERVE_FIELDS = (
    "reserve_usd", "total_usd", "max_loss_usd", "loss_fraction", "previous_fraction", "log_bp",
    "unbuffered_loss_fraction", "unbuffered_log_bp", "risk_scale", "mean_profit_usd",
    "finite_better_than_cash",
)
COMMON_FIELDS = (
    "reserve_usd", "total_usd", "H_log_bp", "B_log_bp", "B_minus_H_log_bp",
    "H_loss_fraction", "B_loss_fraction", "min_b_minus_h_usd",
)


def _require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def _outcomes(rows):
    _require(len(rows) == len(feed.WEIGHTS), "regimes")
    book = rows[0]["book"]
    _require(book in feed.BOOKS, "book")
    navs = []
    for i, (row, weight) in enumerate(zip(rows, feed.WEIGHTS, strict=True)):
        _require(row["version"] == "R19" and row["book"] == book, "version or book")
        _require(type(row["regime"]) is int and row["regime"] == i, "regime")
        _require(isinstance(row["weight"], Fraction) and row["weight"] == weight, "weight")
        nav, status = row["nav_usd"], row["status"]
        if status == "UNKNOWN":
            _require(nav is None, "UNKNOWN NAV")
            navs.append(None)
        else:
            _require(
                status == "PASS" and isinstance(nav, Decimal) and nav.is_finite() and nav > 0,
                "status or NAV",
            )
            navs.append(Fraction(nav))
    return tuple(navs)


def _minimum_reserve(max_loss):
    exact = max(Fraction(0), max_loss / LIMIT - CASH)
    return ceil(exact / CENT) * CENT


def _decimal(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def _log_bp(navs, extra):
    total = CASH + extra
    return 10_000 * sum(
        _decimal(weight) * _decimal((nav + extra) / total).ln()
        for nav, weight in zip(navs, feed.WEIGHTS, strict=True)
    )


def _reserve(navs):
    known = tuple(nav for nav in navs if nav is not None)
    if len(known) < len(navs):
        return {
            "status": "UNKNOWN",
            **dict.fromkeys(RESERVE_FIELDS),
            "known_regimes": len(known),
            "reserve_lower_bound_usd": _minimum_reserve(CASH - min(known)) if known else None,
        }

    max_loss = CASH - min(known)
    extra = _minimum_reserve(max_loss)
    total = CASH + extra
    mean_profit = sum(
        (nav - CASH) * weight for nav, weight in zip(known, feed.WEIGHTS, strict=True)
    )
    return {
        "status": "PASS",
        "reserve_usd": extra,
        "total_usd": total,
        "max_loss_usd": max_loss,
        "loss_fraction": max_loss / total,
        "previous_fraction": max_loss / (total - CENT) if extra else None,
        "log_bp": _log_bp(known, extra),
        "unbuffered_loss_fraction": max_loss / CASH,
        "unbuffered_log_bp": _log_bp(known, Fraction(0)),
        "risk_scale": CASH / total,
        "mean_profit_usd": mean_profit,
        "finite_better_than_cash": mean_profit > 0,
        "known_regimes": len(known),
    }


def _common(navs, views):
    cash_log_bp = Decimal(0)
    if any(views[book]["status"] == "UNKNOWN" for book in ("H", "B")):
        return {"status": "UNKNOWN", **dict.fromkeys(COMMON_FIELDS), "cash_log_bp": cash_log_bp}

    h, b = navs["H"], navs["B"]
    extra = max(views[book]["reserve_usd"] for book in ("H", "B"))
    total = CASH + extra
    h_log, b_log = _log_bp(h, extra), _log_bp(b, extra)
    return {
        "status": "PASS",
        "reserve_usd": extra,
        "total_usd": total,
        "H_log_bp": h_log,
        "B_log_bp": b_log,
        "B_minus_H_log_bp": b_log - h_log,
        "H_loss_fraction": views["H"]["max_loss_usd"] / total,
        "B_loss_fraction": views["B"]["max_loss_usd"] / total,
        "min_b_minus_h_usd": min(y - x for x, y in zip(h, b, strict=True)),
        "cash_log_bp": cash_log_bp,
    }


def _jsonable(value):
    if isinstance(value, Fraction):
        value = _decimal(value)
    if isinstance(value, Decimal):
        decimals = max(12, -value.as_tuple().exponent)
        return format(value.copy_abs() if value == 0 else value, f".{decimals}f")
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    return value


def reserve(rows):
    """Дать минимальный внешний запас с шагом один цент"""
    try:
        with localcontext() as ctx:
            ctx.prec = 64
            return _jsonable(_reserve(_outcomes(rows)))
    except (AttributeError, KeyError, TypeError, DecimalException):
        raise ValueError("STOP rows") from None


def study():
    """Посчитать индивидуальный и общий запас на зафиксированных исходах"""
    books = feed.books("R19")
    _require(set(books) == set(feed.BOOKS), "books")
    _require(all(rows and rows[0]["book"] == book for book, rows in books.items()), "book")
    with localcontext() as ctx:
        ctx.prec = 64
        navs = {book: _outcomes(rows) for book, rows in books.items()}
        views = {book: _reserve(navs[book]) for book in feed.BOOKS}
        return _jsonable(dict(views, common=_common(navs, views)))
