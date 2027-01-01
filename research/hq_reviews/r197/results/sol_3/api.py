"""Точная разность средних дефицитов по сохраненным исходам R197"""

from collections import Counter
from datetime import date
from fractions import Fraction

from r197 import feed

ZERO = Fraction(0)


def _day(value):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("STOP date") from None
    feed.require(day.isoformat() == value and day.month == 12, "date")
    return day


def _scores(group, a, b):
    feed.require(type(group) is tuple, "group")
    horizon = group[0].years
    feed.require(type(horizon) is int and horizon in feed.HORIZONS, "horizon")
    x, y = [], []
    calendar = {}
    previous = None
    for row in group:
        feed.require(type(row.years) is int and row.years == horizon, "horizon")
        start, end = _day(row.start), _day(row.end)
        feed.require(end.year - start.year == horizon and (previous is None or previous < start), "calendar")
        for day in (start, end):
            feed.require(calendar.setdefault(day.year, day) == day, "calendar")
        previous = start
        if row.value is None or row.value.get(a) is None or row.value.get(b) is None:
            return None
        for values, book in ((x, a), (y, b)):
            value = row.value[book]
            feed.require(type(value) in (Fraction, int) and value > 0, "capital")
            values.append(Fraction(value))
    return x, y


def _points(x, y):
    counts = Counter(y)
    counts.subtract(x)
    events = sorted((z, weight) for z, weight in counts.items() if weight)
    points = [(ZERO, ZERO)]
    slope = 0
    for z, change in events:
        old_z, old_delta = points[-1]
        points.append((z, old_delta + (z - old_z) * Fraction(slope, len(x))))
        slope += change
    highest = max(max(x), max(y))
    if points[-1][0] != highest:
        points.append((highest, points[-1][1]))
    return points, events


def _sign(x):
    return (x > 0) - (x < 0)


def _intervals(points):
    output = []

    def append(low, high, low_closed, high_closed, sign):
        if output and output[-1]["sign"] == sign:
            output[-1].update(high=high, high_inclusive=high_closed)
        else:
            output.append(dict(low=low, high=high, low_inclusive=low_closed, high_inclusive=high_closed, sign=sign))

    for (low, dl), (high, dh) in zip(points, points[1:]):
        append(low, low, True, True, _sign(dl))
        if _sign(dl) * _sign(dh) == -1:
            zero = low - dl * (high - low) / (dh - dl)
            append(low, zero, False, False, _sign(dl))
            append(zero, zero, True, True, 0)
            append(zero, high, False, False, _sign(dh))
        else:
            append(low, high, False, False, _sign(dl + dh))
    high, value = points[-1]
    append(high, None, True, False, _sign(value))
    return output


def _switches(intervals):
    return [
        {"low": tie["low"], "high": tie["high"], "from_sign": before["sign"], "to_sign": after["sign"]}
        for before, tie, after in zip(intervals, intervals[1:], intervals[2:])
        if tie["sign"] == 0 and before["sign"] * after["sign"] == -1
    ]


def _shortfall(values, target):
    misses = [target - value for value in values if value < target]
    below = len(misses)
    total = sum(misses, ZERO)
    return {
        "below": below,
        "equal": values.count(target),
        "frequency": Fraction(below, len(values)),
        "depth_usd": total / below if below else None,
        "mean_usd": total / len(values),
    }


def _target_profile(x, y, target):
    left, right = _shortfall(x, target), _shortfall(y, target)
    frequency_effect = depth_effect = None
    if left["below"] and right["below"]:
        frequency_effect = (right["frequency"] - left["frequency"]) * (right["depth_usd"] + left["depth_usd"]) / 2
        depth_effect = (right["depth_usd"] - left["depth_usd"]) * (right["frequency"] + left["frequency"]) / 2
    return {
        "left": left, "right": right, "delta": right["mean_usd"] - left["mean_usd"],
        "frequency_effect_usd": frequency_effect, "depth_effect_usd": depth_effect,
    }


def _mean_conflict(group, a, b, x, y, mean_delta, minimum, maximum):
    if mean_delta == 0:
        return None, "mean_tie"
    target, delta = minimum if mean_delta > 0 else maximum
    if _sign(delta) * _sign(mean_delta) >= 0:
        return None, "no_opposite_strict_preference"

    anchors = []
    for book, values in ((a, x), (b, y)):
        if target in values:
            row = group[values.index(target)]
            anchors.append({"book": book, "start": row.start, "end": row.end})
    return {
        "target": target,
        "delta": delta,
        "preferred_by_mean": a if mean_delta > 0 else b,
        "preferred_by_deficit": a if delta > 0 else b,
        "anchors": anchors,
        "profile": _target_profile(x, y, target),
    }, None


def _serialize(value):
    if isinstance(value, Fraction):
        return feed.ratio(value)
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_serialize(item) for item in value]
    return value


def _unknown(reason):
    return dict.fromkeys(("min_delta", "max_delta", "min_at", "max_at", "intervals", "switches")) | {
        "status": "UNKNOWN",
        "reason": reason,
        "at_targets": dict.fromkeys(map(str, feed.TARGETS)),
    }


def deficits(group, a, b):
    """Вернуть разность дефицитов, точные пороги и области предпочтения"""
    feed.require(a in feed.BOOKS and b in feed.BOOKS and a != b, "books")
    if group is None or group == ():
        return _unknown("empty_group")
    try:
        scores = _scores(group, a, b)
    except (AttributeError, TypeError):
        raise ValueError("STOP group") from None
    if scores is None:
        return _unknown("missing_capital")

    x, y = scores
    points, events = _points(x, y)
    minimum = min(points, key=lambda row: row[1])
    maximum = max(points, key=lambda row: row[1])
    intervals = _intervals(points)
    profiles = {str(z): _target_profile(x, y, Fraction(z)) for z in feed.TARGETS}
    mean_delta = points[-1][1]
    conflict, reason = _mean_conflict(group, a, b, x, y, mean_delta, minimum, maximum)
    return _serialize({
        "status": "PASS",
        "n": len(group),
        "paired_equal": sum(left == right for left, right in zip(x, y, strict=True)),
        "min_delta": minimum[1],
        "max_delta": maximum[1],
        "min_at": minimum[0],
        "max_at": maximum[0],
        "max_outcome": points[-1][0],
        "mean_delta": mean_delta,
        "at_targets": {key: row["delta"] for key, row in profiles.items()},
        "target_profiles": profiles,
        "slope_events": events,
        "intervals": intervals,
        "switches": _switches(intervals),
        "mean_conflict": conflict,
        "mean_conflict_reason": reason,
    })


def study():
    """Применить сравнение ко всем направлениям на трех сроках"""
    cases = {key: deficits(group, a, b) for key, group, a, b in feed.cases()}
    feed.require(len(cases) == 36, "cases")
    by_horizon = {}
    for years in feed.HORIZONS:
        rows = [row for key, row in cases.items() if key.endswith(f"/{years}") and row["status"] == "PASS"]
        by_horizon[str(years)] = {
            "known_directions": len(rows),
            "unknown_directions": len(feed.DIRECTIONS) - len(rows),
            "both_signs": sum(Fraction(row["min_delta"]) < 0 < Fraction(row["max_delta"]) for row in rows),
        }

    conflicts = [
        (key, row["mean_conflict"]) for key, row in cases.items()
        if key.split("/", 1)[0] in feed.PAIRS and row.get("mean_conflict") is not None
    ]
    strongest = max(conflicts, key=lambda item: abs(Fraction(item[1]["delta"])), default=None)
    return {
        "cases": cases,
        "summary": {
            "primary": "B-H/1",
            "by_horizon": by_horizon,
            "strongest_mean_conflict": None if strongest is None else {
                "key": strongest[0], "target": strongest[1]["target"], "delta": strongest[1]["delta"],
            },
        },
    }
