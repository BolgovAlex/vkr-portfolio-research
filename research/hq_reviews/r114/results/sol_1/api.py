"""Ширина состава по прошлым данным и допуск текущего выпуска."""

from datetime import date


FIELDS = {"all": "full", "p60": "p60", "q60": "q60", "p72": "p72", "q72": "q72"}
VENUES = (1, 2, 3)


def _validate_group(group):
    if type(group) is not str or group not in FIELDS:
        raise ValueError("STOP: неизвестная группа истории")


def count(value):
    if type(value) is not str or not (value.isascii() and value.isdecimal()):
        raise ValueError("STOP: ожидается неотрицательное целое в таблице")
    return int(value)


def month_index(month):
    if type(month) is not str or len(month) != 7:
        raise ValueError("STOP: ожидается месяц YYYY-MM")
    try:
        first = date.fromisoformat(month + "-01")
    except ValueError as error:
        raise ValueError("STOP: неверный месяц") from error
    if first.isoformat()[:7] != month:
        raise ValueError("STOP: неверный формат месяца")
    return 12 * first.year + first.month - 1


def venue_rows(rows):
    if not isinstance(rows, (list, tuple)) or len(rows) != len(VENUES):
        raise ValueError("STOP: ожидается три строки одной даты")
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("STOP: строка таблицы должна быть словарем")
    month, signal = rows[0].get("month"), rows[0].get("signal")
    calendar_month = month_index(month)
    if type(signal) is not str:
        raise ValueError("STOP: отсутствует дата сигнала")
    try:
        close = date.fromisoformat(signal)
    except ValueError as error:
        raise ValueError("STOP: неверная дата сигнала") from error
    if close.isoformat() != signal or 12 * close.year + close.month - 1 != calendar_month - 1:
        raise ValueError("STOP: сигнал должен быть в предшествующем месяце")

    by_venue = {}
    for row in rows:
        if (row.get("month"), row.get("signal")) != (month, signal):
            raise ValueError("STOP: в срезе разные даты")
        venue = count(row.get("venue"))
        if venue not in VENUES or venue in by_venue:
            raise ValueError("STOP: неверная или повторная площадка")
        by_venue[venue] = row
    return by_venue


def width(rows, group):
    """Вернуть сумму трех площадок, пустая предыстория дает None."""
    _validate_group(group)
    field = FIELDS[group]
    values = [row.get(field) for row in venue_rows(rows).values()]
    widths = [None if value == "" else count(value) for value in values]
    return None if None in widths else sum(widths)


def eligible(venue, full, p_run, q_run, group):
    """Проверить допуск выпуска на сигнале по известным условиям."""
    _validate_group(group)
    if venue is not None and (type(venue) is not int or venue not in (0, *VENUES)):
        raise ValueError("STOP: неверный код площадки")
    if full is not None and type(full) is not bool:
        raise ValueError("STOP: full должен быть bool или None")
    if any(run is not None and (type(run) is not int or run < 0) for run in (p_run, q_run)):
        raise ValueError("STOP: длина ряда должна быть неотрицательным целым или None")
    if p_run is not None and q_run is not None and p_run > q_run:
        raise ValueError("STOP: строгая история длиннее расширенной")
    if venue == 0 or full is False:
        return "NO"

    if group == "all":
        history_known = True
    else:
        months = int(group[1:])
        if group[0] == "p":
            lower = p_run
            upper = p_run if p_run is not None else q_run
        else:
            lower = q_run if q_run is not None else p_run
            upper = q_run
        if upper is not None and upper < months:
            return "NO"
        history_known = lower is not None and lower >= months
    if history_known and venue is not None and full is True:
        return "YES"
    return "UNKNOWN"
