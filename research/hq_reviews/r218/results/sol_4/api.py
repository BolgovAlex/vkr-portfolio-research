"""Охват годовых окон и сравнение средних R218"""

from collections import Counter
from math import gcd
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r218 import feed


MONTHS = feed.WINDOWS + feed.WIDTH - 1
BOUNDARY = (
    "270 переходов STRICT на разработке, прежние счета. "
    "Охват окон одинаковый, месячные веса неравномерны"
)


def _failed(status, reason):
    return {"status": status, "n": None, "reason": reason}


def _calendar(window_counts):
    month_counts = [
        sum(window_counts[max(0, month - feed.WIDTH + 1):month + 1])
        for month in range(MONTHS)
    ]
    return {
        "window_total": sum(window_counts),
        "month_total": sum(month_counts),
        "window_min": min(window_counts),
        "window_max": max(window_counts),
        "month_min": min(month_counts),
        "month_max": max(month_counts),
    }


def coverage(c):
    if c is None:
        return _failed("UNKNOWN", "MISSING_CASE")
    try:
        name, n, copies, sets = (c[key] for key in ("id", "n", "copies", "sets"))
        ready = c["ready"]
        logs = {book: c["books"][book]["log"] for book in feed.BOOKS}
    except KeyError:
        return _failed("UNKNOWN", "MISSING_FIELD")
    except TypeError:
        return _failed("STOP", "INVALID_CASE")

    if None in (name, n, copies, sets):
        return _failed("UNKNOWN", "MISSING_CALENDAR")
    if not isinstance(name, str) or name not in feed.SCHEMES:
        return _failed("STOP", "UNKNOWN_SCHEME")
    if type(n) is not int or type(copies) is not int or (n, copies) != feed.SCHEMES[name]:
        return _failed("STOP", "CALENDAR_SIZE")
    try:
        feed.validate(name, sets)
    except (ValueError, TypeError):
        return _failed("STOP", "CALENDAR_CONFLICT")

    series = (ready, *logs.values())
    if any(values is None for values in series):
        return _failed("UNKNOWN", "MISSING_SERIES")
    if any(
        not isinstance(values, (tuple, list)) or len(values) != feed.WINDOWS
        for values in series
    ):
        return _failed("STOP", "SERIES_LENGTH")
    if any(value is None for values in series for value in values):
        return _failed("UNKNOWN", "MISSING_VALUE")
    if any(type(value) is not int for values in series for value in values):
        return _failed("STOP", "INVALID_VALUE")
    if any(not 0 <= count <= feed.WIDTH for count in ready):
        return _failed("STOP", "INVALID_READY_COUNT")

    frequencies = Counter(start for row in sets for start in row)
    calendar = _calendar([frequencies[i] for i in range(feed.WINDOWS)])
    denominator = n * feed.SIZE
    if (
        calendar["window_total"] != denominator
        or calendar["month_total"] != denominator * feed.WIDTH
    ):
        return _failed("STOP", "CALENDAR_TOTAL")

    pooled = {book: sum(values) for book, values in logs.items()}
    weighted = {book: sum(values[i] for row in sets for i in row) for book, values in logs.items()}
    if any(weighted[book] != copies * pooled[book] for book in feed.BOOKS):
        return _failed("STOP", "LINEAR_MEAN")

    complete_ready = [count == feed.WIDTH for count in ready]
    readiness = Counter(sum(complete_ready[i] for i in row) for row in sets)
    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        pairs[pair] = {
            "mean_sign": feed.sign(weighted[left] - weighted[right], denominator),
            "pooled_sign": feed.sign(pooled[left] - pooled[right], feed.WINDOWS),
        }
    return {
        "status": "OK",
        "n": n,
        "calendar": calendar,
        "full_ready_counts": {str(years): readiness[years] for years in range(feed.SIZE + 1)},
        "pairs": pairs,
    }


def _missing_cases(status, reason):
    return {name: _failed(status, reason) for name in feed.SCHEMES}


def _cases():
    try:
        supplied = feed.cases()
    except (FileNotFoundError, KeyError):
        return _missing_cases("UNKNOWN", "MISSING_INPUT")
    except ValueError as exc:
        if str(exc) in ("STOP нет локального R217_DATA", "STOP недоступен локальный вход"):
            return _missing_cases("UNKNOWN", "MISSING_INPUT")
        return _missing_cases("STOP", "INPUT_CONFLICT")

    cases = {}
    for c in supplied:
        name = c.get("id")
        if name not in feed.SCHEMES or name in cases:
            return _missing_cases("STOP", "SCHEME_CONFLICT")
        cases[name] = coverage(c)
    return {
        name: cases.get(name, _failed("UNKNOWN", "MISSING_CASE"))
        for name in feed.SCHEMES
    }


def _panel(cases, status):
    title = "Знак чистого логарифмического роста при равном охвате"
    answer = (
        f"В наборе {feed.SIZE} окно. Полный охват дают {feed.SCHEMES['EVEN'][0]} "
        f"наборов EVEN и отдельно {feed.SCHEMES['RUN'][0]} наборов RUN"
    )
    labels = {-1: "-", 0: "0", 1: "+"}
    rows = []
    for pair in feed.PAIRS:
        row = [pair]
        for name in feed.SCHEMES:
            case = cases[name]
            if case["status"] == "OK":
                signs = case["pairs"][pair]
                row.extend([labels[signs["mean_sign"]], labels[signs["pooled_sign"]]])
            else:
                row.extend([case["status"]] * 2)
        rows.append(row)
    return {
        "title": title,
        "answer": answer if status == "OK" else status,
        "columns": ["Пара", "EVEN по наборам", "EVEN на всех окнах", "RUN по наборам", "RUN на всех окнах"],
        "rows": rows,
        "note": (
            "Знак средней годовой лог-разности слева минус справа. "
            "EVEN использует 37 наборов, RUN 259, по 21 окну в наборе. "
            "Общий знаменатель по всем окнам 259. 0 обозначает полосу близости"
        ),
    }


def study():
    cases = _cases()
    statuses = {case["status"] for case in cases.values()}
    status = "STOP" if "STOP" in statuses else "UNKNOWN" if "UNKNOWN" in statuses else "OK"
    return {
        "cases": cases,
        "summary": {
            "status": status,
            "max_set_size_with_full_cover": feed.SIZE,
            "minimum_sets_with_equal_coverage": feed.WINDOWS // gcd(feed.WINDOWS, feed.SIZE),
            "windows": feed.WINDOWS,
            "boundary": BOUNDARY,
        },
        "panel": _panel(cases, status),
    }
