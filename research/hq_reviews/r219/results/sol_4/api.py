"""Длительность ниже пика по месячным и редким отметкам R219"""

from itertools import pairwise
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r219 import feed


BOUNDARY = (
    "270 месячных закрытий STRICT на разработке. "
    "Для открытых участков наблюдается срок до конца данных"
)


def _failed(status, reason):
    return {"status": status, "n": None, "reason": reason}


def _below_peak(levels):
    peak = levels[0]
    below = [False]
    for level in levels[1:]:
        below.append(level < peak)
        peak = max(peak, level)
    return below


def _bounds(marks, sparse):
    lower = sum(sparse)
    first_gap = next((i for i, (a, b) in enumerate(pairwise(marks)) if b - a > 1), None)
    if first_gap is None:
        return lower, lower

    months = marks[-1]
    unmarked = months + 1 - len(marks)
    fixed_prefix_peaks = sum(not below for below in sparse[1:first_gap + 1])
    with_hidden_peak = months - fixed_prefix_peaks - 1
    without_hidden_peak = lower + unmarked
    return lower, max(with_hidden_peak, without_hidden_peak)


def _book(levels, marks):
    monthly = _below_peak(levels)
    sparse = _below_peak(tuple(levels[i] for i in marks))
    true_at_marks = sum(monthly[i] for i in marks[1:])
    sparse_below = sum(sparse)
    lower, upper = _bounds(marks, sparse)
    return {
        "below": sum(monthly),
        "true_at_marks": true_at_marks,
        "sparse_below": sparse_below,
        "missed_at_marks": true_at_marks - sparse_below,
        "hidden_intervals": sum(
            not monthly[a] and not monthly[b] and any(monthly[a + 1:b])
            for a, b in pairwise(marks)
        ),
        "lower": lower,
        "upper": upper,
    }


def _sign(left, right):
    return int(left > right) - int(left < right)


def _compare(left, right):
    low = _sign(left["lower"], right["upper"])
    high = _sign(left["upper"], right["lower"])
    return {
        "below_sign": _sign(left["below"], right["below"]),
        "bounds_status": "KNOWN" if low == high else "UNKNOWN",
    }


def sampling(c):
    if c is None:
        return _failed("UNKNOWN", "MISSING_CASE")
    try:
        name, months, marks = (c[key] for key in ("id", "months", "marks"))
        paths = {book: c["net"][book] for book in feed.BOOKS}
    except KeyError:
        return _failed("UNKNOWN", "MISSING_FIELD")
    except TypeError:
        return _failed("STOP", "INVALID_CASE")

    if any(value is None for value in (name, months, marks, *paths.values())):
        return _failed("UNKNOWN", "MISSING_SERIES_OR_CALENDAR")
    if name != "STRICT" or type(months) is not int or months != feed.MONTHS:
        return _failed("STOP", "CALENDAR_CONFLICT")
    if not isinstance(marks, (list, tuple)) or tuple(marks) != feed.MARKS:
        return _failed("STOP", "MARKS_CONFLICT")
    if any(not isinstance(path, (list, tuple)) or len(path) != months + 1 for path in paths.values()):
        return _failed("STOP", "PATH_LENGTH")
    if any(level is None for path in paths.values() for level in path):
        return _failed("UNKNOWN", "MISSING_LEVEL")
    if any(type(level) is not int for path in paths.values() for level in path):
        return _failed("STOP", "INVALID_LEVEL")

    books = {book: _book(values, marks) for book, values in paths.items()}
    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        pairs[pair] = _compare(books[left], books[right])
    return {"status": "OK", "n": months, "books": books, "pairs": pairs}


def _case():
    try:
        cases = feed.cases()
    except (FileNotFoundError, KeyError):
        return _failed("UNKNOWN", "MISSING_INPUT")
    except (ValueError, TypeError) as exc:
        missing = ("STOP нет локального входа R219_DATA", "STOP нет доступа к входу")
        if str(exc) in missing:
            return _failed("UNKNOWN", "MISSING_INPUT")
        return _failed("STOP", "INPUT_CONFLICT")
    if not cases:
        return _failed("UNKNOWN", "MISSING_CASE")
    if len(cases) != 1:
        return _failed("STOP", "CASE_COUNT")
    return sampling(cases[0])


def _panel(row):
    title = "Что пропускают редкие отметки капитала"
    if row["status"] != "OK":
        return {
            "title": title,
            "answer": row["status"],
            "columns": ["Счет", "Статус"],
            "rows": [[book, row["status"]] for book in feed.BOOKS],
            "note": BOUNDARY,
        }

    books = row["books"]
    rows = []
    for book in feed.BOOKS:
        b = books[book]
        rows.append([
            book,
            str(b["below"]),
            str(b["true_at_marks"]),
            f"{b['sparse_below']} / {b['missed_at_marks']}",
            str(b["hidden_intervals"]),
            f"{b['lower']} - {b['upper']}",
        ])
    return {
        "title": title,
        "answer": f"H ниже пика на {books['H']['below']} закрытиях, M на {books['M']['below']} из {row['n']}",
        "columns": [
            "Счет", "Месяцы ниже пика", "Отметки ниже месячного пика",
            "Отметки ниже редкого пика / пропуск", "Скрытые интервалы", "Границы числа месяцев",
        ],
        "rows": rows,
        "note": (
            "270 месячных закрытий и 23 отметки после старта. "
            "Скрытые случаи считаются на 23 интервалах между отметками с учетом "
            "последнего шестимесячного отрезка. Границы достижимы при произвольных "
            "положительных уровнях между отметками"
        ),
    }


def study():
    row = _case()
    summary = {"status": row["status"], "n": row["n"], "boundary": BOUNDARY}
    if row["status"] == "OK":
        summary["below_H_M"] = {book: row["books"][book]["below"] for book in ("H", "M")}
        summary["pairs_known_from_bounds"] = sum(
            pair["bounds_status"] == "KNOWN" for pair in row["pairs"].values()
        )
    else:
        summary["reason"] = row["reason"]
    return {"cases": {"STRICT": row}, "summary": summary, "panel": _panel(row)}
