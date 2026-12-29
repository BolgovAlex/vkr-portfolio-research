"""Ширина и непрерывность месячных срезов без обращения к концу состава."""

from collections import Counter
from datetime import date
from fractions import Fraction
import re
from typing import NoReturn


FIELDS = ("n", "positive", "tail21", "tail63", "tail126", "full", "signed")
PANEL = ("panel1", "panel62")
WINDOWS = (25, 35, 40, 50)
THRESHOLDS = (500, 1000, 2000, 2500, 3000)
LAST_YEAR = 2021
TRAINING_MONTHS = 60


def _reject(location, status="STOP") -> NoReturn:
    raise ValueError(f"{status} {location}")


def month_number(value):
    if value is None:
        _reject("calendar/return_month", "UNKNOWN")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value) or value.startswith("0000"):
        _reject(f"calendar/{value}")
    return int(value[:4]) * 12 + int(value[5:]) - 1


def _signal(value, month):
    if value is None:
        _reject("calendar/signal", "UNKNOWN")
    try:
        signal = date.fromisoformat(value)
    except (ValueError, TypeError) as error:
        raise ValueError(f"STOP calendar/signal/{value}") from error
    if signal.isoformat() != value or signal.year * 12 + signal.month != month:
        _reject(f"calendar/signal/{value}")
    return value


def _width(value, location):
    if value is not None and (type(value) is not int or value < 0):
        _reject(location)
    return value


def _nested(values, location):
    known = [value for value in values if value is not None]
    if any(left < right for left, right in zip(known, known[1:])):
        _reject(location)


def normalize_months(rows):
    """Проверить календарь и сохранить неизвестность зависимых ценовых окон."""
    if rows is None:
        _reject("calendar", "UNKNOWN")
    result = []
    previous = None
    for row in rows:
        if row is None:
            _reject("calendar/row", "UNKNOWN")
        if not isinstance(row, dict):
            _reject("calendar/row")
        month = row.get("return_month")
        number = month_number(month)
        if previous is not None:
            if number <= previous:
                _reject(f"calendar/{month}/order")
            if number != previous + 1:
                _reject(f"calendar/{month}/gap", "UNKNOWN")
        signal = _signal(row.get("signal"), number)
        status = row.get("status")
        if status is None:
            _reject(f"calendar/{month}/status", "UNKNOWN")
        if status not in ("OK", "UNKNOWN"):
            _reject(f"calendar/{month}/status")
        widths = {field: _width(row.get(field), f"{month}/{field}") for field in (*FIELDS, *PANEL)}
        if status == "UNKNOWN":
            widths.update(dict.fromkeys(FIELDS))
        _nested((widths[field] for field in FIELDS[:-1]), f"{month}/price_nesting")
        _nested((widths[field] for field in ("n", "signed", "full")), f"{month}/signed_nesting")
        _nested((widths[field] for field in PANEL), f"{month}/panel_nesting")
        result.append(dict(return_month=month, signal=signal, status=status, **widths))
        previous = number
    if not result:
        _reject("calendar", "UNKNOWN")
    return result


def window(rows, years, through=LAST_YEAR):
    start = through - years + 1
    return [row for row in rows if start <= int(row["return_month"][:4]) <= through]


def history_stats(rows, field):
    """Точные суммы и ширина по всему окну, медиана в целых или половинах."""
    widths = [row[field] for row in rows]
    known = [value for value in widths if value is not None]
    result: dict[str, str | int | Fraction | None] = dict(
        field=field, months=len(rows), pairs=None, minimum=None, first_min_signal=None,
        median=None, first_min_return_month=None, known_months=len(known),
        n_pairs=None, lost_from_n=None, status="UNKNOWN",
    )
    if not rows or len(known) != len(rows):
        return result
    ordered = sorted(known)
    count = len(ordered)
    twice_median = ordered[(count - 1) // 2] + ordered[count // 2]
    minimum = ordered[0]
    first = next(row for row in rows if row[field] == minimum)
    pairs = sum(ordered)
    result.update(pairs=pairs, minimum=minimum, first_min_signal=first["signal"],
                  median=Fraction(twice_median, 2), first_min_return_month=first["return_month"], status="OK")
    if field in FIELDS and all(row["n"] is not None for row in rows):
        n_pairs = sum(row["n"] for row in rows)
        result["n_pairs"] = n_pairs
        result["lost_from_n"] = n_pairs - pairs
    return result


def _run_blocks(rows, flags, allow_unknown=False):
    runs = []
    current = []
    for row, flag in zip(rows, flags):
        if flag is True or (flag is None and allow_unknown):
            current.append(row)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs, current


def _full_years(rows):
    counts = Counter(row["return_month"][:4] for row in rows)
    return tuple(int(year) for year, count in sorted(counts.items()) if count == 12)


def _bounds(label, block):
    return {f"{label}_from": block[0]["return_month"] if block else None,
            f"{label}_through": block[-1]["return_month"] if block else None,
            f"{label}_months": len(block),
            f"{label}_full_years": len(_full_years(block)),
            f"{label}_complete_12m_blocks": len(block) // 12}


def _stop_at(rows, flags, index, label):
    if index is None:
        return {f"{label}_month": None, f"{label}_signal": None, f"{label}_reason": "WINDOW_BOUNDARY"}
    return {f"{label}_month": rows[index]["return_month"], f"{label}_signal": rows[index]["signal"],
            f"{label}_reason": "UNKNOWN" if flags[index] is None else "BELOW_THRESHOLD"}


def threshold_history(rows, field, threshold, training_months=TRAINING_MONTHS):
    """Подтвержденные участки и календарь после резерва истории внутри окна."""
    if type(threshold) is not int or threshold < 0:
        _reject("threshold")
    if type(training_months) is not int or training_months < 0:
        _reject("training_months")
    flags = [None if row[field] is None else row[field] >= threshold for row in rows]
    runs, ending = _run_blocks(rows, flags)
    possible_runs, possible_ending = _run_blocks(rows, flags, allow_unknown=True)
    longest = max(runs, key=len, default=[])
    first_stop = next((i for i, flag in enumerate(flags) if flag is not True), None)
    previous = len(rows) - len(ending) - 1 if len(ending) < len(rows) else None
    passing = _full_years([row for row, flag in zip(rows, flags) if flag is True])

    reserve = flags[:training_months]
    remaining_rows, remaining_flags = rows[training_months:], flags[training_months:]
    _, remaining_ending = _run_blocks(remaining_rows, remaining_flags)
    remaining_pass = _full_years([row for row, flag in zip(remaining_rows, remaining_flags) if flag is True])
    within_ending_after_training = ending[training_months:]
    if False in reserve:
        training_status = "BELOW_THRESHOLD"
    elif len(reserve) < training_months or None in reserve:
        training_status = "UNKNOWN"
    else:
        training_status = "WIDTH_OK"

    return dict(
        field=field, threshold=threshold, months=len(rows), known_months=len(rows) - flags.count(None),
        status="UNKNOWN" if None in flags or not rows else "OK",
        **_bounds("ending", ending), ending_possible_months=len(possible_ending),
        **_stop_at(rows, flags, previous, "ending_previous"),
        **_stop_at(rows, flags, first_stop, "first_unpassed"),
        **_bounds("longest", longest), longest_possible_months=max(map(len, possible_runs), default=0),
        passing_years=len(passing), passing_calendar_years="|".join(map(str, passing)),
        reserved_months=len(reserve), reserved_passing_months=reserve.count(True),
        reserved_unknown_months=reserve.count(None), reserved_width_status=training_status,
        after_reserve_from=remaining_rows[0]["return_month"] if remaining_rows else None,
        after_reserve_calendar_years=len(_full_years(remaining_rows)), after_reserve_passing_years=len(remaining_pass),
        after_reserve_passing_calendar_years="|".join(map(str, remaining_pass)),
        after_reserve_ending_months=len(remaining_ending),
        after_reserve_ending_full_years=len(_full_years(remaining_ending)),
        **_bounds("ending_after_training", within_ending_after_training),
    )
