"""Конечная потеря и максимальная просадка на общих окнах M03 R2."""

from collections import Counter
from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction

from r189 import feed


BALANCES = ("cash_usd", "pending_usd", "rights_usd", "equity_usd")


def _validate_paths(left, right):
    if len(left) != len(right):
        raise ValueError("STOP calendar")
    if not left:
        raise ValueError("UNKNOWN paths")
    control = right[0].get("book")
    if control not in feed.BOOKS[1:]:
        raise ValueError("STOP books")
    previous = None
    for h, m in zip(left, right):
        if h.get("book") != "H" or m.get("book") != control:
            raise ValueError("STOP books")
        try:
            day = date.fromisoformat(h["date"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("STOP calendar") from None
        if (
            h["date"] != day.isoformat() or m.get("date") != h["date"]
            or (previous is not None and day <= previous)
            or h.get("point") != m.get("point")
        ):
            raise ValueError("STOP calendar")
        previous = day
        for row in (h, m):
            nav = row.get("nav_usd")
            balances = [row.get(key) for key in BALANCES]
            if any(not isinstance(value, D) or not value.is_finite()
                   for value in (nav, *balances)):
                raise ValueError("STOP balances")
            if nav <= 0 or sum(map(Fraction, balances)) != Fraction(nav):
                raise ValueError("STOP balances")
    return control


def _risk(segment):
    start = segment[0]["nav_usd"]
    peak = start
    peak_index = high = low = 0
    min_factor = Fraction(1)
    for index, row in enumerate(segment[1:], 1):
        nav = row["nav_usd"]
        if nav > peak:
            peak, peak_index = nav, index
        factor = Fraction(nav) / Fraction(peak)
        if factor < min_factor:
            min_factor, high, low = factor, peak_index, index
    terminal = segment[-1]["nav_usd"], start
    trough_from_peak = segment[low]["nav_usd"], segment[high]["nav_usd"]
    return terminal, trough_from_peak, high, low


def _loss(factor):
    end, base = factor
    return 1 - end / base


def _exact_loss_diff(left, right):
    left_end, left_base = map(Fraction, left)
    right_end, right_base = map(Fraction, right)
    return right_end / right_base - left_end / left_base


def _pct(value):
    return format(100 * value, ".12f")


def _exposure(segment, peak, trough):
    shares = [row["equity_usd"] / row["nav_usd"] for row in segment[:-1]]
    return {
        "start_equity_pct": _pct(shares[0]),
        "mean_equity_pct": _pct(sum(shares) / len(shares)),
        "observations": len(shares),
        "peak": segment[peak]["date"],
        "trough": segment[trough]["date"],
    }


def _ordering(loss_diff, drawdown_diff):
    if loss_diff == 0 or drawdown_diff == 0:
        return "TIE"
    return "OPPOSITE" if (loss_diff > 0) != (drawdown_diff > 0) else "SAME"


def pair(left, right, windows):
    """Сравнить H и заданный M по 12-интервальным окнам общего календаря."""
    book = _validate_paths(left, right)
    result = []
    orders = Counter()
    h_lower_loss = 0
    largest = None
    largest_abs = -1
    previous = -1
    with localcontext() as ctx:
        ctx.prec = 70
        for window in windows:
            index = window.get("window")
            if type(index) is not int or index <= previous:
                raise ValueError("STOP windows")
            previous = index
            try:
                h = feed.section(left, window)
                m = feed.section(right, window)
                points = [row["point"] for row in h if row.get("point") is not None]
            except (KeyError, TypeError):
                raise ValueError("STOP bounds") from None
            if points != list(range(index, index + 13)):
                raise ValueError("STOP bounds")

            hl, hd, hp, ht = _risk(h)
            ml, md, mp, mt = _risk(m)
            loss_diff = _exact_loss_diff(hl, ml)
            drawdown_diff = _exact_loss_diff(hd, md)
            h_loss, m_loss = _loss(hl), _loss(ml)
            h_drawdown, m_drawdown = _loss(hd), _loss(md)
            order = _ordering(loss_diff, drawdown_diff)
            orders[order] += 1
            h_lower_loss += order == "OPPOSITE" and loss_diff < 0
            result.append({
                "window": index,
                "start": window["start"],
                "end": window["end"],
                "loss_left_pct": _pct(h_loss),
                "loss_right_pct": _pct(m_loss),
                "drawdown_left_pct": _pct(h_drawdown),
                "drawdown_right_pct": _pct(m_drawdown),
                "loss_diff_pp": _pct(h_loss - m_loss),
                "drawdown_diff_pp": _pct(h_drawdown - m_drawdown),
                "ordering": order,
            })

            if abs(drawdown_diff) > largest_abs:
                largest_abs = abs(drawdown_diff)
                largest = {
                    "window": index,
                    "drawdown_diff_pp": result[-1]["drawdown_diff_pp"],
                    "left": _exposure(h, hp, ht),
                    "right": _exposure(m, mp, mt),
                }

    return {
        "pair": f"H-{book}",
        "windows": result,
        "opposite_count": orders["OPPOSITE"],
        "same_count": orders["SAME"],
        "tie_count": orders["TIE"],
        "h_lower_loss_higher_drawdown": h_lower_loss,
        "m_lower_loss_higher_drawdown": orders["OPPOSITE"] - h_lower_loss,
        "boundary_windows": [row for row in result if row["window"] in (0, 12)],
        "largest_drawdown_gap": largest,
        "status": "OK" if result else "UNKNOWN",
    }


def study():
    paths = feed.paths()
    windows = feed.windows()
    if [window["window"] for window in windows] != list(range(13)):
        raise ValueError("STOP windows")
    return {
        f"H-{book}": pair(paths["H"], paths[book], windows)
        for book in feed.BOOKS[1:]
    }
