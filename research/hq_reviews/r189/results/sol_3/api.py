"""Остатки и потоки на сохраненных отрезках M03 R2"""

from datetime import date
from decimal import Decimal, DecimalException, localcontext

from r189 import feed

BALANCES = {
    "cash_change_usd": "cash_usd",
    "pending_change_usd": "pending_usd",
    "rights_change_usd": "rights_usd",
    "equity_change_usd": "equity_usd",
}
FLOWS = ("gross_usd", "fee_usd")
ADDITIVE = ("nav_change_usd", *BALANCES, *FLOWS, "steps")


def _require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def _amount(row, key):
    value = row.get(key)
    if type(value) is int:
        return Decimal(value)
    _require(isinstance(value, Decimal) and value.is_finite(), key)
    return value


def _date(value):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("STOP date") from None
    _require(day.isoformat() == value, "date")
    return day


def _account(segment, window):
    _require(bool(segment), "segment")
    book = segment[0]["book"]
    _require(isinstance(book, str) and bool(book), "book")
    previous_date = None
    totals = dict.fromkeys(FLOWS, Decimal(0))

    for row in segment:
        day = _date(row["date"])
        _require(row["book"] == book, "book")
        levels = {key: _amount(row, key) for key in BALANCES.values()}
        nav = _amount(row, "nav_usd")
        _require(nav == sum(levels.values()), "nav_usd")
        if previous_date is None:
            opening, opening_nav = levels, nav
        else:
            _require(day > previous_date, "date")
            for key in FLOWS:
                value = _amount(row, key)
                _require(value >= 0, key)
                totals[key] += value
        previous_date = day

    changes = {key: levels[field] - opening[field] for key, field in BALANCES.items()}
    nav_change = nav - opening_nav
    cash_change = changes["cash_change_usd"]
    return {
        "book": book,
        "window": window,
        "start": segment[0]["date"],
        "end": segment[-1]["date"],
        "steps": len(segment) - 1,
        "nav_change_usd": nav_change,
        **changes,
        "noncash_change_usd": nav_change - cash_change,
        **totals,
        "opposite": cash_change < 0 < nav_change or nav_change < 0 < cash_change,
    }


def _window_account(segment):
    _require(bool(segment), "segment")
    window = segment[0]["point"]
    _require(type(window) is int and 0 <= window <= 12, "point")
    return _account(segment, window)


def _jsonable(value):
    if isinstance(value, Decimal):
        decimals = max(8, -value.as_tuple().exponent)
        return format(abs(value) if value == 0 else value, f".{decimals}f")
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def account(segment):
    """Вернуть изменения остатков и потоки после первого закрытия окна"""
    try:
        with localcontext() as ctx:
            ctx.prec = 50
            return _jsonable(_window_account(segment))
    except (KeyError, TypeError, AttributeError, DecimalException):
        raise ValueError("STOP segment") from None


def _boundary(rows, windows, views):
    first, last = windows[0], windows[-1]
    lo, join = first["lo"], first["hi"]
    initial = _account(rows[:lo + 1], None)
    after_initial = _account(rows[lo:], None)
    full = _account(rows, None)
    for key in ADDITIVE:
        _require(views[0][key] + views[-1][key] == after_initial[key], key)
        _require(initial[key] + after_initial[key] == full[key], key)
    return {
        "windows": [first["window"], last["window"]],
        "join_date": rows[join]["date"],
        "join_gross_usd": _amount(rows[join], "gross_usd"),
        "join_fee_usd": _amount(rows[join], "fee_usd"),
        "initial": initial,
        "after_initial": after_initial,
        "full": full,
    }


def study():
    """Применить денежную сверку к четырем книгам и 13 исходным окнам"""
    paths, windows = feed.paths(), feed.windows()
    _require(set(paths) == set(feed.BOOKS), "books")
    _require([w["window"] for w in windows] == list(range(13)), "windows")
    calendar = [(row["date"], row["point"]) for row in paths["H"]]
    _require(len(calendar) == 503, "date")
    first, last = windows[0], windows[-1]
    _require(first["lo"] == 1 and first["hi"] == last["lo"] and last["hi"] == len(calendar) - 1, "bounds")

    results, opposite_cases = {}, []
    with localcontext() as ctx:
        ctx.prec = 50
        for book in feed.BOOKS:
            rows = paths[book]
            _require(rows[0]["book"] == book and rows[0]["phase"] == "START", "book")
            _require([(row["date"], row["point"]) for row in rows] == calendar, "date")
            views = [_window_account(feed.section(rows, w)) for w in windows]
            opposite = [row for row in views if row["opposite"]]
            opposite_cases.extend(opposite)
            cash_up = sum(row["cash_change_usd"] > 0 for row in opposite)
            results[book] = {
                "windows": views,
                "opposite_count": len(opposite),
                "cash_up_nav_down": cash_up,
                "cash_down_nav_up": len(opposite) - cash_up,
                "max_gap_window": max(views, key=lambda row: abs(row["noncash_change_usd"]))["window"],
                "boundary": _boundary(rows, windows, views),
            }
        example = max(
            opposite_cases,
            key=lambda row: (row["nav_change_usd"] < 0, abs(row["noncash_change_usd"]), -row["window"]),
            default=None,
        )
        return _jsonable({
            "books": results,
            "windows_analyzed": sum(len(r["windows"]) for r in results.values()),
            "opposite_count": len(opposite_cases),
            "opposite_example": example,
        })
