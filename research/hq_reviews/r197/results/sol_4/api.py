"""Исключение календарного года из эмпирического сравнения R133"""

from datetime import date
from fractions import Fraction

from r197 import feed


ZERO = Fraction(0)
UNKNOWN = {
    "status": "UNKNOWN",
    "n": None,
    "supplement": None,
    "k": None,
    "holds": None,
    "equal": None,
}


def _jsonable(value):
    if isinstance(value, Fraction):
        return feed.ratio(value)
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def _validate(group, a, b):
    if a not in feed.BOOKS or b not in feed.BOOKS or a == b:
        raise ValueError("STOP")
    if group is None or group == ():
        return False
    if not isinstance(group, tuple) or not isinstance(group[0], feed.Outcome):
        raise ValueError("STOP")

    horizon = group[0].years
    previous_start = previous_end = ""
    dates = {}
    if type(horizon) is not int or horizon not in feed.HORIZONS:
        raise ValueError("STOP")
    complete = True
    for row in group:
        if not isinstance(row, feed.Outcome) or row.years != horizon:
            raise ValueError("STOP")
        start, end = date.fromisoformat(row.start), date.fromisoformat(row.end)
        if (
            row.start != start.isoformat()
            or row.end != end.isoformat()
            or not feed.YEARS[0] - 1 <= start.year < end.year <= feed.YEARS[-1]
            or start.month != 12 or end.month != 12
            or end.year - start.year != horizon
            or row.start <= previous_start
            or row.end <= previous_end
            or type(row.ready) is not int
            or not 0 <= row.ready <= 12 * horizon
        ):
            raise ValueError("STOP")
        if dates.setdefault(start.year, start) != start or dates.setdefault(end.year, end) != end:
            raise ValueError("STOP")
        previous_start, previous_end = row.start, row.end
        if row.value is None:
            complete = False
            continue
        if not isinstance(row.value, dict):
            raise ValueError("STOP")
        for book in (a, b):
            value = row.value.get(book)
            if value is None:
                complete = False
            elif not isinstance(value, Fraction) or value <= 0:
                raise ValueError("STOP")
    return complete


def _measure(group, a, b):
    n = len(group)
    if not n:
        return UNKNOWN | {"n": 0, "reason": "EMPTY_AFTER_EXCLUSION"}

    x = sorted(row.value[a] for row in group)
    y = sorted(row.value[b] for row in group)
    prefix = ZERO
    peak = None
    limit = 0
    for k, (l, r) in enumerate(zip(x, y, strict=True), 1):
        prefix += r - l
        lag = prefix / k
        if peak is None or lag > peak:
            peak, limit = lag, k
    return {
        "status": "PASS",
        "n": n,
        "supplement": max(ZERO, peak),
        "k": limit,
        "holds": peak <= 0,
        "equal": x == y,
    }


def _extremes(years):
    known = [(year, row["supplement"]) for year, row in years.items() if row["status"] == "PASS"]
    if not known:
        return None
    lo = min(s for _, s in known)
    hi = max(s for _, s in known)
    return {
        "low": lo,
        "low_years": [int(year) for year, value in known if value == lo],
        "high": hi,
        "high_years": [int(year) for year, value in known if value == hi],
    }


def _sensitivity(group, a, b):
    if not _validate(group, a, b):
        unknown = UNKNOWN | {"n": None if group is None else len(group), "reason": "MISSING_BASELINE"}
        return {
            "status": "UNKNOWN", "reason": "MISSING_BASELINE", "baseline": None,
            "baseline_detail": unknown, "changed": [],
            "years": {str(year): unknown | {"n": None} for year in feed.YEARS},
            "extremes": None,
        }
    base = _measure(group, a, b)
    years = {
        str(year): _measure([row for row in group if not row.includes(year)], a, b)
        for year in feed.YEARS
    }
    changed = [
        year
        for year in feed.YEARS
        if years[str(year)]["status"] == "PASS" and years[str(year)]["holds"] != base["holds"]
    ]
    return {
        "status": "PASS",
        "baseline": base["supplement"],
        "baseline_detail": base,
        "changed": changed,
        "years": years,
        "extremes": _extremes(years),
    }


def sensitivity(group, a, b):
    """Исключить каждый год с полным набором пересекающих его отрезков"""
    try:
        return _jsonable(_sensitivity(group, a, b))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("STOP") from None


def _relation(forward, backward):
    if forward is None or backward is None:
        return "UNKNOWN"
    if forward and backward:
        return "EQUAL"
    if forward:
        return "LEFT"
    if backward:
        return "RIGHT"
    return "INCOMPARABLE"


def _order_changes(cases):
    output = {}
    for h in feed.HORIZONS:
        for pair in feed.PAIRS:
            forward = cases[f"{pair}/{h}"]
            backward = cases[f"{pair[::-1]}/{h}"]
            baseline = _relation(forward["baseline_detail"]["holds"], backward["baseline_detail"]["holds"])
            transitions, reversals = {}, []
            for year in feed.YEARS:
                current = _relation(forward["years"][str(year)]["holds"], backward["years"][str(year)]["holds"])
                if current != baseline and current != "UNKNOWN" and baseline != "UNKNOWN":
                    transitions.setdefault(current, []).append(year)
                    if {baseline, current} == {"LEFT", "RIGHT"}:
                        reversals.append(year)
            output[f"{pair}/{h}"] = {"baseline": baseline, "changed_to": transitions, "strict_reversals": reversals}
    return output


def _start_example(group, report):
    year = 2001
    selected = [row for row in group if int(row.start[:4]) == year - 1]
    if len(selected) != 1:
        raise ValueError("STOP")
    removed = selected[0]
    return {
        "key": "H-B/5",
        "year": year,
        "all_overlapping": report["years"][str(year)],
        "only_one_start": _measure([row for row in group if row is not removed], "H", "B"),
        "all_removed_starts": [row.start for row in group if row.includes(year)],
        "one_removed_start": removed.start,
    }


def study():
    """Собрать 36 направлений, обе стороны порядка и контроль одного старта"""
    cases = {}
    example_group = None
    for key, group, a, b in feed.cases():
        if key in cases:
            raise ValueError("STOP")
        cases[key] = _sensitivity(group, a, b)
        if key == "H-B/5":
            example_group = group
    if set(cases) != {f"{pair}/{h}" for pair in feed.DIRECTIONS for h in feed.HORIZONS}:
        raise ValueError("STOP")

    counts = {}
    for h in feed.HORIZONS:
        reports = [cases[f"{pair}/{h}"] for pair in feed.DIRECTIONS]
        omissions = [row for report in reports for row in report["years"].values()]
        sizes = [row["n"] for row in omissions if row["status"] == "PASS"]
        counts[str(h)] = {
            "directions": len(reports),
            "directions_changed": sum(bool(r["changed"]) for r in reports),
            "year_direction_changes": sum(len(r["changed"]) for r in reports),
            "min_remaining": min(sizes, default=None),
            "max_remaining": max(sizes, default=None),
            "unknown_omissions": sum(r["status"] == "UNKNOWN" for r in omissions),
        }
    return _jsonable({
        "cases": cases,
        "summary": {
            "by_horizon": counts,
            "order_changes": _order_changes(cases),
            "remove_one_start_example": (
                _start_example(example_group, cases["H-B/5"])
                if cases["H-B/5"]["status"] == "PASS" else None
            ),
        },
    })
