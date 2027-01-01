"""Перекрытие годовых окон на сохраненных месячных интервалах M03 R2"""

from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

from r189 import feed


WINDOWS = 13
YEAR_STEPS = 12
STEPS = 24
NAV_PARTS = ("cash_usd", "pending_usd", "rights_usd", "equity_usd")


def _text(number):
    return format(number, "f") if number.as_tuple().exponent <= -8 else f"{number:.8f}"


def _calendar(rows, windows):
    ordered = sorted(windows, key=lambda w: w["window"])
    if [w["window"] for w in ordered] != list(range(WINDOWS)):
        raise ValueError("STOP")

    calendar = []
    for w in ordered:
        segment = feed.section(rows, w)
        points = [r["point"] for r in segment if r["point"] is not None]
        if (
            points != list(range(w["window"], w["window"] + YEAR_STEPS + 1))
            or (date.fromisoformat(w["end"]) - date.fromisoformat(w["start"])).days != w["days"]
        ):
            raise ValueError("STOP")
        calendar.append(set(points[1:]))

    covered = rows[ordered[0]["lo"] : ordered[-1]["hi"] + 1]
    book = covered[0]["book"]
    prior_day = ""
    boundaries = []
    for row in covered:
        day, nav, point = row["date"], row["nav_usd"], row["point"]
        if (
            row["book"] != book
            or row["phase"] == "START"
            or date.fromisoformat(day).isoformat() != day
            or day <= prior_day
            or not isinstance(nav, Decimal)
            or not nav.is_finite()
            or nav <= 0
            or nav != sum(row[key] for key in NAV_PARTS)
        ):
            raise ValueError("STOP")
        if point is not None:
            boundaries.append(row)
        prior_day = day
    if [p["point"] for p in boundaries] != list(range(STEPS + 1)):
        raise ValueError("STOP")
    return book, boundaries, calendar


def _overlap(rows, windows):
    book, boundaries, calendar = _calendar(rows, windows)
    counts = [sum(step in window for window in calendar) for step in range(1, STEPS + 1)]
    joint = [[len(left & right) for right in calendar] for left in calendar]

    nav = [p["nav_usd"] for p in boundaries]
    factors = [end / start for start, end in zip(nav[:-1], nav[1:], strict=True)]
    logs = [factor.ln() for factor in factors]
    window_logs = [(nav[i + YEAR_STEPS] / nav[i]).ln() for i in range(WINDOWS)]
    mean_rolling = sum(window_logs) / WINDOWS
    mean_boundary = (window_logs[0] + window_logs[-1]) / 2

    weights = [Decimal(count) / WINDOWS for count in counts]
    repeat_weights = [Decimal(2 * count - WINDOWS) / (2 * WINDOWS) for count in counts]
    contributions = [weight * log for weight, log in zip(repeat_weights, logs, strict=True)]
    worst = min(range(STEPS), key=factors.__getitem__)
    strongest = max(range(STEPS), key=lambda i: abs(contributions[i]))
    largest = max(range(STEPS), key=contributions.__getitem__)
    weights_by_step = [
        {
            "step": i + 1,
            "start": boundaries[i]["date"],
            "end": boundaries[i + 1]["date"],
            "count": counts[i],
            "rolling_log_weight": _text(weights[i]),
            "boundary_log_weight": "0.50000000",
            "difference_log_weight": _text(repeat_weights[i]),
        }
        for i in range(STEPS)
    ]
    monthly = [
        {
            "step": i + 1,
            "simple_growth_pct": _text(100 * (factors[i] - 1)),
            "log_growth_pct": _text(100 * logs[i]),
            "repeat_contribution_log_pp": _text(100 * contributions[i]),
        }
        for i in range(STEPS)
    ]
    middle = YEAR_STEPS
    return {
        "book": book,
        "counts": counts,
        "joint_steps": joint,
        "worst_step": worst + 1,
        "worst_count": counts[worst],
        "boundary_growth_pct": _text(100 * (nav[-1] / nav[0] - 1)),
        "rolling_mean_log_pct": _text(100 * mean_rolling),
        "boundary_mean_log_pct": _text(100 * mean_boundary),
        "repeat_effect_log_pp": _text(100 * (mean_rolling - mean_boundary)),
        "weights_by_step": weights_by_step,
        "monthly": monthly,
        "worst_month": weights_by_step[worst] | monthly[worst],
        "largest_abs_contribution": weights_by_step[strongest] | monthly[strongest],
        "largest_signed_contribution": weights_by_step[largest] | monthly[largest],
        "boundary": {
            "start": boundaries[0]["date"],
            "middle": boundaries[middle]["date"],
            "end": boundaries[-1]["date"],
            "start_nav_usd": _text(nav[0]),
            "middle_nav_usd": _text(nav[middle]),
            "end_nav_usd": _text(nav[-1]),
            "first_factor": _text(nav[middle] / nav[0]),
            "second_factor": _text(nav[-1] / nav[middle]),
            "full_factor": _text(nav[-1] / nav[0]),
        },
    }


def overlap(rows, windows):
    """Посчитать общие интервалы, веса и денежную основу без стартовой операции"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        try:
            return _overlap(rows, windows)
        except (KeyError, TypeError, ValueError):
            raise ValueError("STOP") from None


def study():
    """Взять четыре исходных пути и один общий календарь через feed"""
    rows, windows = feed.paths(), feed.windows()
    if set(rows) != set(feed.BOOKS):
        raise ValueError("STOP")
    base = [(r["date"], r["point"]) for r in rows[feed.BOOKS[0]]]
    if len(base) != 503 or any([(r["date"], r["point"]) for r in path] != base for path in rows.values()):
        raise ValueError("STOP")

    books = {book: overlap(rows[book], windows) for book in feed.BOOKS}
    first = books[feed.BOOKS[0]]
    calendar = {
        "windows": WINDOWS,
        "distinct_steps": STEPS,
        "interval_occurrences": sum(first["counts"]),
        "repeat_occurrences": sum(first["counts"]) - STEPS,
        "pairs_sharing_steps": sum(
            n > 0 for i, row in enumerate(first["joint_steps"]) for n in row[i + 1 :]
        ),
        "total_pairs": WINDOWS * (WINDOWS - 1) // 2,
        "counts": first["counts"],
        "joint_steps": first["joint_steps"],
        "weights_by_step": first["weights_by_step"],
    }
    for book, report in books.items():
        if report["book"] != book:
            raise ValueError("STOP")
        for key in ("counts", "joint_steps", "weights_by_step"):
            if report.pop(key) != calendar[key]:
                raise ValueError("STOP")
    return {"status": "OK", "calendar": calendar, "books": books}
