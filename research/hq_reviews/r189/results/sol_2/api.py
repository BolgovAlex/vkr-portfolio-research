"""Потери и восстановление внутри сохраненных окон M03 R2"""

from collections import defaultdict
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction

from r189 import feed


_BALANCE = ("cash_usd", "pending_usd", "rights_usd", "equity_usd")
_DROP = Fraction(1, 10)


def _require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def _amount(row, key):
    value = row.get(key)
    if value is None:
        raise ValueError(f"UNKNOWN нет оценки {key}")
    _require(type(value) in (Decimal, int) and Decimal(value).is_finite(), f"денежное поле {key}")
    return Decimal(value)


def _usd(value):
    integer, _, decimals = format(value, "f").partition(".")
    return f"{integer}.{decimals.ljust(8, '0')}"


def _pct(ratio):
    if ratio is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        return f"{Decimal(100 * ratio.numerator) / Decimal(ratio.denominator):.12f}"


def _read_window(segment):
    if len(segment) < 2:
        raise ValueError("UNKNOWN недостаточно закрытий окна")
    _require(all(type(r) is dict for r in segment), "формат дневного окна")
    book = segment[0].get("book")
    window = segment[0].get("point")
    _require(book in feed.BOOKS and type(window) is int and 0 <= window <= 12, "книга или окно")
    days, nav = [], []
    with localcontext() as ctx:
        ctx.prec = 60
        for r in segment:
            _require(r.get("book") == book, "смешаны книги окна")
            try:
                day = date.fromisoformat(r.get("date"))
            except (TypeError, ValueError):
                raise ValueError("STOP дата закрытия") from None
            _require(day.isoformat() == r["date"] and (not days or day > days[-1]), f"порядок дат {book} {window}")
            capital = _amount(r, "nav_usd")
            _require(sum(_amount(r, k) for k in _BALANCE) == capital, f"состав NAV {book} {r['date']}")
            days.append(day)
            nav.append(capital)
    _require(nav[0] > 0, "неположительный начальный NAV")
    return book, window, days, nav


def _drawdown(values):
    high = peak = trough = 0
    depth = Fraction(0)
    for i, current in enumerate(values[1:], 1):
        if current > values[high]:
            high = i
        else:
            candidate = 1 - current / values[high]
            if candidate > depth:
                depth, peak, trough = candidate, high, i
    recovery = 0 if not depth else next((
        i for i in range(trough + 1, len(values)) if values[i] >= values[peak]
    ), None)
    return depth, peak, trough, recovery


def _span(days, start, end):
    if end is None:
        return None
    return {"days": (days[end] - days[start]).days, "steps": end - start}


def path(segment):
    """Посчитать конечную потерю, минимум и максимальную просадку внутри одного окна"""
    book, window, days, nav = _read_window(tuple(segment))
    values = tuple(map(Fraction, nav))
    minimum = min(range(len(values)), key=values.__getitem__)
    loss = 1 - values[-1] / values[0]
    from_start = 1 - values[minimum] / values[0]
    drawdown, peak, trough, recovery = _drawdown(values)
    _require(drawdown >= from_start >= loss and from_start >= 0, "порядок мер потери")
    gain = loss < 0
    return {
        "book": book, "window": window,
        "start": days[0].isoformat(), "end": days[-1].isoformat(),
        "loss_pct": _pct(loss), "from_start_pct": _pct(from_start), "drawdown_pct": _pct(drawdown),
        "drawdown_minus_from_start_pp": _pct(drawdown - from_start),
        "start_nav_usd": _usd(nav[0]), "end_nav_usd": _usd(nav[-1]),
        "minimum": days[minimum].isoformat(), "min_nav_usd": _usd(nav[minimum]),
        "peak_nav_usd": _usd(nav[peak]), "trough_nav_usd": _usd(nav[trough]),
        "peak": days[peak].isoformat(), "trough": days[trough].isoformat(),
        "recovery": days[recovery].isoformat() if recovery is not None else None,
        "recovery_nav_usd": _usd(nav[recovery]) if recovery is not None else None,
        "recovered_by_end": recovery is not None,
        "recovery_status": "NO_DRAWDOWN" if not drawdown else "RECOVERED" if recovery is not None else "UNKNOWN",
        "gain": gain, "gain_with_drop": gain and drawdown >= _DROP,
        "timing": {
            "window": _span(days, 0, len(days) - 1),
            "start_to_minimum": _span(days, 0, minimum),
            "peak_to_trough": _span(days, peak, trough),
            "peak_to_recovery": _span(days, peak, recovery),
            "trough_to_recovery": _span(days, trough, recovery),
            "trough_to_window_end": _span(days, trough, len(days) - 1),
        },
    }


def _share(count, total):
    return {
        "count": count, "denominator": total,
        "pct": _pct(Fraction(count, total)) if total else None,
        "status": "COUNTED" if total else "NO_DENOMINATOR",
    }


def _counts(windows):
    n = len(windows)
    gains = sum(w["gain"] for w in windows)
    hits = sum(w["gain_with_drop"] for w in windows)
    return {
        "windows": n, "gains": gains,
        "gain_with_drop_of_all": _share(hits, n),
        "gain_with_drop_of_gains": _share(hits, gains),
        "recovered": sum(w["recovery_status"] == "RECOVERED" for w in windows),
        "recovery_unknown": sum(w["recovery_status"] == "UNKNOWN" for w in windows),
        "no_drawdown": sum(w["recovery_status"] == "NO_DRAWDOWN" for w in windows),
    }


def _repetitions(windows):
    groups = defaultdict(list)
    for r in windows:
        if r["peak"] != r["trough"]:
            groups[r["peak"], r["trough"]].append(r)
    return [
        {
            "peak": peak, "trough": trough, "drawdown_pct": repeated[0]["drawdown_pct"],
            "windows": [w["window"] for w in repeated],
            "starts": [w["start"] for w in repeated],
            "gain_with_drop_windows": [w["window"] for w in repeated if w["gain_with_drop"]],
            "recovered_windows": [w["window"] for w in repeated if w["recovered_by_end"]],
        }
        for (peak, trough), repeated in sorted(groups.items()) if len(repeated) > 1
    ]


def _deepest_gain(windows):
    def key(r):
        ratio = 1 - Fraction(r["trough_nav_usd"]) / Fraction(r["peak_nav_usd"])
        return -ratio, r["start"], r["book"]

    return min((r for r in windows if r["gain"]), key=key, default=None)


def study():
    paths = feed.paths()
    calendar = feed.windows()
    _require(set(paths) == set(feed.BOOKS), "состав книг")
    _require([w["window"] for w in calendar] == list(range(13)), "календарь окон")
    dates = [r["date"] for r in paths[feed.BOOKS[0]]]
    _require(len(dates) == 503 and calendar[0]["end"] == calendar[-1]["start"], "календарь пути")
    books = {}
    all_windows = []
    for book in feed.BOOKS:
        rows = paths[book]
        _require([r["date"] for r in rows] == dates and rows[0]["book"] == book, "общий календарь")
        reports = []
        for w in calendar:
            segment = feed.section(rows, w)
            points = [r["point"] for r in segment if r["point"] is not None]
            _require(points == list(range(w["window"], w["window"] + 13)), "границы интервалов")
            r = path(segment)
            _require(r["timing"]["window"] == {"days": w["days"], "steps": w["steps"]}, "длина окна")
            reports.append(r)
        all_windows.extend(reports)
        books[book] = {
            "counts": _counts(reports),
            "windows": reports,
            "repeated_episodes": _repetitions(reports),
        }
    deepest = _deepest_gain(all_windows)
    hits = [r for r in all_windows if r["gain_with_drop"]]
    return {
        "overall": _counts(all_windows),
        "boundary_pair": _counts([r for r in all_windows if r["window"] in (0, 12)]),
        "books": books,
        "deepest_gain": {"status": "COUNTED" if deepest else "NO_GAIN", "case": deepest},
        "gain_with_drop_distinct_book_episodes": len({(r["book"], r["peak"], r["trough"]) for r in hits}),
        "gain_with_drop_distinct_date_pairs": len({(r["peak"], r["trough"]) for r in hits}),
        "adaptive_var": "UNKNOWN",
    }
