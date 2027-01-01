from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from r193 import feed


ZERO = Decimal(0)
BP = Decimal(10000)


def _calendar(left, right):
    if any(not isinstance(book, dict) or not isinstance(book.get("nav"), dict)
           for book in (left, right)):
        raise ValueError("STOP")
    dates = tuple(left["nav"])
    if len(dates) < 3 or dates != tuple(right["nav"]):
        raise ValueError("STOP")
    try:
        if dates != tuple(sorted(dates)) or any(date.fromisoformat(d).isoformat() != d for d in dates):
            raise ValueError("STOP")
    except (TypeError, ValueError):
        raise ValueError("STOP") from None
    index = {day: k for k, day in enumerate(dates)}
    for book in (left, right):
        signals = book.get("signals")
        if not isinstance(signals, (list, tuple)) or len(signals) < 2:
            raise ValueError("STOP")
        previous = 0
        for signal in signals:
            if not isinstance(signal, dict):
                raise ValueError("STOP")
            day, execution = signal.get("signal"), signal.get("execution")
            if not isinstance(day, str) or not isinstance(execution, str):
                raise ValueError("STOP")
            close = index.get(execution, 0)
            if close <= previous or index.get(day) != close - 1:
                raise ValueError("STOP")
            previous = close

    intervals = feed.intervals(left)
    if (
        intervals != feed.intervals(right)
        or intervals[0][0] != dates[1]
        or intervals[-1][1] != dates[-1]
    ):
        raise ValueError("STOP")
    return dates, index, intervals


def _ratios(left_nav, right_nav, dates):
    ratios = []
    for day in dates:
        a, b = left_nav[day], right_nav[day]
        if any(value is not None and
               (not isinstance(value, Decimal) or not value.is_finite() or value <= 0)
               for value in (a, b)):
            raise ValueError("STOP")
        ratios.append(None if a is None or b is None else Fraction(a) / Fraction(b))
    if ratios[0] is not None and ratios[0] != 1:
        raise ValueError("STOP")
    return ratios


def _move_bp(before, after):
    if before is None or after is None:
        return None
    ratio = after / before
    return BP * (Decimal(ratio.numerator).ln() - Decimal(ratio.denominator).ln())


def _sum_known(values):
    return None if None in values else sum(values, ZERO)


def _movement(values):
    if None in values:
        return None, None
    up = sum((change for change in values if change > 0), ZERO)
    down = -sum((change for change in values if change < 0), ZERO)
    gross = up + down
    # Эквивалент 1 - |сумма| / сумма модулей без вычитания близких чисел
    return gross, 2 * min(up, down) / gross if gross else None


def _extremes(rows, key):
    if any(row[key] is None for row in rows):
        return {"low": None, "high": None}
    return {"low": min(rows, key=lambda row: row[key]), "high": max(rows, key=lambda row: row[key])}


def _lag(dates, ratios):
    if None in ratios:
        return dict(days=None, start=None, end=None, continues_at_end=None)
    longest, run = 0, 0
    start = end = None
    for i, ratio in enumerate(ratios):
        run = run + 1 if ratio < 1 else 0
        if run > longest:
            longest = run
            start, end = dates[i - run + 1], dates[i]
    return dict(days=longest, start=start, end=end, continues_at_end=end == dates[-1])


def path(left, right):
    """Разлагает путь разрыва H минус контроль по закрытиям"""
    dates, index, intervals = _calendar(left, right)
    ratios = _ratios(left["nav"], right["nav"], dates)
    with localcontext() as ctx:
        ctx.prec = 70
        ctx.rounding = ROUND_HALF_EVEN
        return _path_result(left["nav"], right["nav"], dates, index, intervals, ratios)


def _path_result(left_nav, right_nav, dates, index, intervals, ratios):
    changes = [None] + [_move_bp(a, b) for a, b in zip(ratios, ratios[1:])]
    daily = []
    rows = []
    for number, (start, end) in enumerate(intervals, 1):
        i, j = index[start], index[end]
        for k in range(i + 1, j + 1):
            daily.append(dict(date=dates[k], interval=number, execution=(k == j), change_bp=changes[k]))
        rows.append({
            "start": start,
            "end": end,
            "net_bp": _move_bp(ratios[i], ratios[j]),
            "execution_bp": changes[j],
            "other_bp": _sum_known(changes[i + 1 : j]),
        })

    daily_abs, daily_cancellation = _movement(changes[2:])
    monthly_abs, monthly_cancellation = _movement([row["net_bp"] for row in rows])
    peak_date = peak_abs = peak_signed = None
    if None not in ratios:
        # Отношения сравниваются точно, в том числе при взаимно обратных значениях
        peak = max(range(len(ratios)), key=lambda k: max(ratios[k], 1 / ratios[k]))
        peak_date = dates[peak]
        peak_signed = _move_bp(ratios[0], ratios[peak])
        peak_abs = abs(peak_signed)
    end = dates[-1]
    return {
        "status": "UNKNOWN" if None in ratios else "PASS",
        "start_date": dates[0],
        "initial_end": dates[1],
        "end_date": end,
        "initial_bp": changes[1],
        "total_bp": _move_bp(ratios[1], ratios[-1]),
        "execution_bp": _sum_known([row["execution_bp"] for row in rows]),
        "other_bp": _sum_known([row["other_bp"] for row in rows]),
        "daily_abs_bp": daily_abs,
        "monthly_abs_bp": monthly_abs,
        "daily_cancellation": daily_cancellation,
        "monthly_cancellation": monthly_cancellation,
        "end_bp": _move_bp(ratios[0], ratios[-1]),
        "end_gap_usd": left_nav[end] - right_nav[end] if ratios[-1] is not None else None,
        "peak_abs_bp": peak_abs,
        "peak_bp": peak_signed,
        "peak_date": peak_date,
        "longest_lag": _lag(dates, ratios),
        "daily_extremes": _extremes(daily, "change_bp"),
        "monthly_extremes": _extremes(rows, "net_bp"),
        "rows": rows,
        "daily": daily,
    }


def _json_values(value):
    if isinstance(value, Decimal):
        return format(value, ".18f")
    if isinstance(value, dict):
        return {key: _json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_values(item) for item in value]
    return value


def study():
    books = feed.books()
    result = {}
    for control in feed.CONTROLS:
        pair = path(books["H"], books[control])
        if len(pair["rows"]) != 24 or len(pair["daily"]) != 501:
            raise ValueError("STOP")
        result[control] = pair
    with localcontext() as ctx:
        ctx.rounding = ROUND_HALF_EVEN
        return _json_values(result)
