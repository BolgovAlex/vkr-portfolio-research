"""Прямые подстановки и унаследованное состояние в годовых окнах R133"""

from bisect import bisect_right
from collections import Counter
from datetime import date
from itertools import combinations

from r190 import feed


MONTHS = 300
STRICT_MONTHS = 270
YEAR = 12


def _check_calendar(months):
    if not isinstance(months, list) or len(months) != MONTHS:
        raise ValueError("STOP")
    previous = None
    for step, row in enumerate(months, 1):
        day, end = date.fromisoformat(row["day"]), date.fromisoformat(row["end"])
        if (
            type(row["step"]) is not int
            or row["step"] != step
            or day.isoformat() != row["day"]
            or end.isoformat() != row["end"]
            or 12 * (end.year - day.year) + end.month - day.month != 1
            or (previous is not None and day != previous)
        ):
            raise ValueError("STOP")
        previous = end


def _exposure(months, book, steps):
    windows = []
    for i in range(len(months) - YEAR + 1):
        before = bisect_right(steps, i)
        after = bisect_right(steps, i + YEAR)
        windows.append({
            "window": i,
            "direct_steps": steps[before:after],
            "prior": before > 0,
        })
    direct = sum(bool(w["direct_steps"]) for w in windows)
    inherited = sum(w["prior"] and not w["direct_steps"] for w in windows)
    return {
        "book": book,
        "dates": [months[step - 1]["end"] for step in steps],
        "direct": direct,
        "inherited_only": inherited,
        "strict": len(windows) - direct - inherited,
        "hits": sum(len(w["direct_steps"]) for w in windows),
        "windows": windows,
    }


def exposure(months, book):
    """Отделить флаги внутри окна от подстановок, уже вошедших в начальную оценку"""
    try:
        if book not in feed.BOOKS:
            raise ValueError("STOP")
        _check_calendar(months)
        if any(type(row[book]) is not bool for row in months):
            raise ValueError("STOP")
        return _exposure(months, book, [row["step"] for row in months if row[book]])
    except (KeyError, TypeError, ValueError):
        raise ValueError("STOP") from None


def _window_dates(months, i):
    return {"window": i, "start": months[i]["day"], "end": months[i + YEAR - 1]["end"]}


def _range(months, indices):
    return (
        {"first": _window_dates(months, indices[0]), "last": _window_dates(months, indices[-1])}
        if indices else None
    )


def _summary(months, report):
    windows = report["windows"]
    histogram = Counter(len(w["direct_steps"]) for w in windows)
    direct = [w["window"] for w in windows if w["direct_steps"]]
    inherited = [w["window"] for w in windows if w["prior"] and not w["direct_steps"]]
    return {
        **{key: value for key, value in report.items() if key != "windows"},
        "direct_count_distribution": {str(k): histogram[k] for k in range(max(histogram) + 1)},
        "direct_window_range": _range(months, direct),
        "inherited_only_window_range": _range(months, inherited),
        "affected_window_range": _range(months, sorted(direct + inherited)),
        "inherited_only_starts": [_window_dates(months, i) for i in inherited],
        "inherited_only_calendar_years": [
            {
                **_window_dates(months, i),
                "prior_direct_dates": [day for day in report["dates"] if day <= months[i]["day"]],
            }
            for i in inherited if i % YEAR == 0
        ],
    }


def _check_reference(months, reports):
    strict_flags = [r["strict"] for r in months]
    if strict_flags != [True] * STRICT_MONTHS + [False] * (MONTHS - STRICT_MONTHS):
        raise ValueError("STOP")
    accounts, risks, phases = feed.accounts(), feed.risks(), feed.phases()
    if set(accounts) != set(feed.BOOKS) or set(risks) != set(feed.BOOKS):
        raise ValueError("STOP")

    phase_rows = {(r["book"], r["phase"]): r for r in phases}
    if len(phases) != len(phase_rows) or set(phase_rows) != {
        (book, phase) for book in feed.BOOKS for phase in range(YEAR)
    }:
        raise ValueError("STOP")

    known_windows = STRICT_MONTHS - YEAR + 1
    phase_sizes = Counter(i % YEAR for i in range(known_windows))
    for book, report in reports.items():
        by_scope = accounts[book]
        if set(by_scope) != {"STRICT", "FLAT"}:
            raise ValueError("STOP")
        for scope, size in (("STRICT", STRICT_MONTHS), ("FLAT", MONTHS)):
            account = by_scope[scope]
            end = months[size - 1]["end"]
            substitutions = sum(day <= end for day in report["dates"])
            actual = (
                account["book"], account["scope"], account["months"], account["end"], account["substitutions"]
            )
            if actual != (book, scope, size, end, substitutions) or (scope == "STRICT" and substitutions):
                raise ValueError("STOP")
        by_phase = [phase_rows[book, phase] for phase in range(YEAR)]
        if (
            risks[book]["windows"] != known_windows
            or any(r["windows"] != phase_sizes[r["phase"]] for r in by_phase)
            or sum(r["above_25"] for r in by_phase) != risks[book]["above_25"]
        ):
            raise ValueError("STOP")
    return known_windows


def study():
    """Сверить горизонты и собрать разрезы без двойного счета общих дат и окон"""
    months = feed.months()
    reports = {book: exposure(months, book) for book in feed.BOOKS}
    known_windows = _check_reference(months, reports)
    steps = [row["step"] for row in months if any(row[b] for b in feed.BOOKS)]
    union = _exposure(months, "UNION", steps)
    total_windows = len(union["windows"])
    date_sets = {book: set(report["dates"]) for book, report in reports.items()}
    direct_sets = {
        book: {w["window"] for w in report["windows"] if w["direct_steps"]}
        for book, report in reports.items()
    }
    events = []
    for step in steps:
        row = months[step - 1]
        first, last = max(0, step - YEAR), min(step - 1, total_windows - 1)
        events.append({
            "step": step,
            "end": row["end"],
            "books": [book for book in feed.BOOKS if row[book]],
            "windows": last - first + 1,
            "start_range": _range(months, [first, last]),
        })

    return {
        "status": "OK",
        "calendar": {
            "months": len(months),
            "start": months[0]["day"],
            "strict_end": months[STRICT_MONTHS - 1]["end"],
            "end": months[-1]["end"],
            "windows": total_windows,
            "strict_horizon_windows": known_windows,
            "conditional_horizon_windows": total_windows - known_windows,
        },
        "books": {book: _summary(months, r) for book, r in reports.items()},
        "union": _summary(months, union),
        "date_events": events,
        "dates_common_to_all": sorted(set.intersection(*date_sets.values())),
        "pair_overlaps": [
            {
                "pair": f"{a}-{b}",
                "dates": sorted(date_sets[a] & date_sets[b]),
                "date_count": len(date_sets[a] & date_sets[b]),
                "direct_window_count": len(direct_sets[a] & direct_sets[b]),
            }
            for a, b in combinations(feed.BOOKS, 2)
        ],
    }
