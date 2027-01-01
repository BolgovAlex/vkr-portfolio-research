"""Сопоставление готовых книг M03 R2 на общем календаре."""

from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction
from itertools import groupby

from r188 import feed


BALANCES = ("cash_usd", "pending_usd", "rights_usd", "equity_usd")
CONTROLS = feed.BOOKS["M03"][1:]


def _bp(ratio):
    return (D(ratio.numerator) / D(ratio.denominator)).ln() * 10_000


def _number(value):
    return format(value, ".12f")


def _money(value):
    units, _, fraction = format(value, "f").partition(".")
    return f"{units}.{fraction.ljust(8, '0')}"


def _aligned_ratios(left, right, right_book, intervals):
    previous = None
    points = {}
    ratios = []
    for index, (h, m) in enumerate(zip(left, right)):
        if h.get("book") != "H" or m.get("book") != right_book:
            raise ValueError("STOP books")
        try:
            day = date.fromisoformat(h["date"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("STOP calendar") from None
        if (
            h["date"] != day.isoformat() or m.get("date") != h["date"]
            or (previous is not None and day <= previous)
        ):
            raise ValueError("STOP calendar")
        previous = day
        phase = h.get("phase")
        if not phase or phase != m.get("phase") or (phase == "START") != (index == 0):
            raise ValueError("STOP phase")
        point = h.get("point")
        if point != m.get("point"):
            raise ValueError("STOP points")
        if point is not None:
            if (
                index == 0 or type(point) is not int or type(m["point"]) is not int
                or not 0 <= point <= intervals
                or (points and point <= next(reversed(points)))
            ):
                raise ValueError("STOP points")
            points[point] = index

        for row in (h, m):
            nav = row.get("nav_usd")
            balances = [row.get(key) for key in BALANCES]
            if any(not isinstance(value, D) or not value.is_finite()
                   for value in (nav, *balances)):
                raise ValueError("STOP balances")
            if nav <= 0 or min(balances) < 0 or sum(map(Fraction, balances)) != Fraction(nav):
                raise ValueError("STOP balances")
        ratios.append(Fraction(h["nav_usd"]) / Fraction(m["nav_usd"]))

    if len(points) != intervals + 1:
        raise ValueError("UNKNOWN points")
    return ratios, list(points.values())


def _exposure(rows):
    episodes = []
    for no_equity, group in groupby(rows, key=lambda row: row["equity_usd"] == 0):
        if no_equity:
            days = list(group)
            episodes.append({
                "start": days[0]["date"], "end": days[-1]["date"], "steps": len(days),
            })
    zero = sum(episode["steps"] for episode in episodes)
    full = sum(row["equity_usd"] == row["nav_usd"] for row in rows)
    return {
        "book": rows[0]["book"],
        "observations": len(rows),
        "zero_equity": zero,
        "partial_equity": len(rows) - zero - full,
        "full_equity": full,
        "mean_equity_pct": _number(
            100 * sum(row["equity_usd"] / row["nav_usd"] for row in rows) / len(rows)
        ),
        "longest_zero_equity": max((episode["steps"] for episode in episodes), default=0),
        "zero_episodes": episodes,
    }


def _last_balance(row):
    nav = row["nav_usd"]
    return {
        "book": row["book"],
        **{key: _money(row[key]) for key in ("nav_usd", *BALANCES)},
        "share_pct": {key: _number(100 * row[key] / nav) for key in BALANCES},
    }


def _s01(control, monthly):
    keys = ("monthly_log_bp", "delta_bp", "lower_bp", "upper_bp",
            "drawdown_diff_pp", "turnover_diff_pp")
    values = [control.get(key) for key in keys]
    if any(not isinstance(value, D) or not value.is_finite() for value in values):
        raise ValueError("STOP control")
    published, delta, lower, upper, drawdown, turnover = values
    if delta <= 0 or lower > upper or abs(monthly - published) > D("0.000000005"):
        raise ValueError("STOP control")
    limits = {"drawdown": drawdown <= 5, "turnover": turnover <= 25}
    if control.get("limits_met") != str(all(limits.values())):
        raise ValueError("STOP limits")
    if not all(isinstance(control.get(key), str) and control[key]
               for key in ("verdict", "adaptive_var")):
        raise ValueError("STOP control")
    return {
        **{key: _number(value) for key, value in zip(keys, values)},
        "equivalent_interval": -delta < lower and upper < delta,
        "h_return_condition": monthly >= delta and lower > 0,
        "m_return_condition": monthly <= -delta and upper < 0,
        "comparative_limits": limits,
    }


def _extreme(returns, points, rows, positive):
    candidates = (i for i, ratio in enumerate(returns) if (ratio > 1 if positive else ratio < 1))
    index = (max if positive else min)(candidates, key=returns.__getitem__, default=None)
    if index is None:
        return None
    return {
        "start": rows[points[index]]["date"],
        "end": rows[points[index + 1]]["date"],
        "log_bp": _number(_bp(returns[index])),
    }


def compare(left, right, control):
    """Разложить H минус M от старта и отдельно на интервалах S01."""
    if len(left) != len(right):
        raise ValueError("STOP calendar")
    if not right:
        raise ValueError("UNKNOWN points")
    book = right[0].get("book")
    pair = f"H-{book}"
    intervals = control.get("intervals")
    if (
        book not in CONTROLS or control.get("pair") != pair
        or type(intervals) is not int or intervals < 1
    ):
        raise ValueError("STOP control")

    ratios, points = _aligned_ratios(left, right, book, intervals)
    returns = [ratios[b] / ratios[a] for a, b in zip(points, points[1:])]
    positive = sum(ratio > 1 for ratio in returns)
    negative = sum(ratio < 1 for ratio in returns)
    s01_ratio = ratios[points[-1]] / ratios[points[0]]
    total_ratio = ratios[-1] / ratios[0]

    def leader(left_level, right_level):
        return "H" if left_level > right_level else book if left_level < right_level else "TIE"

    with localcontext() as ctx:
        ctx.prec = 70
        s01_bp = _bp(s01_ratio)
        monthly = s01_bp / intervals
        s01 = _s01(control, monthly)
        return {
            "pair": pair,
            "total_log_bp": _number(_bp(total_ratio)),
            "initial_log_bp": _number(_bp(ratios[points[0]] / ratios[0])),
            "monthly_log_bp": _number(monthly),
            "positive": positive,
            "zero": intervals - positive - negative,
            "negative": negative,
            "verdict": control["verdict"],
            "limits_met": all(s01["comparative_limits"].values()),
            "adaptive_var": control["adaptive_var"],
            "calendar": {
                "start": left[0]["date"], "end": left[-1]["date"],
                "s01_start": left[points[0]]["date"], "s01_end": left[points[-1]]["date"],
                "observations": len(left), "intervals": intervals,
            },
            "s01_total_log_bp": _number(s01_bp),
            "after_s01_log_bp": _number(_bp(ratios[-1] / ratios[points[-1]])),
            "leaders": {
                "by_count": leader(positive, negative),
                "by_s01_growth": leader(s01_ratio, 1),
                "by_total_growth": leader(total_ratio, 1),
            },
            "extremes": {
                "largest_positive": _extreme(returns, points, left, positive=True),
                "largest_negative": _extreme(returns, points, left, positive=False),
            },
            "s01": s01,
            "end_allocation": {
                "left": _last_balance(left[-1]),
                "right": _last_balance(right[-1]),
                "difference_usd": {
                    key: _money(left[-1][key] - right[-1][key])
                    for key in ("nav_usd", *BALANCES)
                },
            },
            "exposure": {"left": _exposure(left), "right": _exposure(right)},
        }


def study():
    paths = feed.paths("M03")
    controls = feed.controls()
    by_pair = {control["pair"]: control for control in controls}
    expected = {f"H-{book}" for book in CONTROLS}
    if set(by_pair) != expected or len(controls) != len(expected):
        raise ValueError("STOP control")
    return {
        f"H-{book}": compare(paths["H"], paths[book], by_pair[f"H-{book}"])
        for book in CONTROLS
    }
