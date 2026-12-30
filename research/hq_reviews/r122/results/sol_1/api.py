"""Перенос количества по сохраненным исполнениям одной книги"""

from collections import defaultdict
from collections.abc import Mapping
from datetime import date
from fractions import Fraction


YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
LAST_DATE = "2021-12-31"


def _require(row, fields, source):
    if not isinstance(row, Mapping) or not fields <= row.keys():
        raise ValueError(f"{source}: отсутствуют обязательные поля")


def iso_day(value, source):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{source}: ожидается дата YYYY-MM-DD") from error
    if day.isoformat() != value or value > LAST_DATE:
        raise ValueError(f"{source}: дата вне формата или допуска")
    return value


def integer(value, source):
    if type(value) is int or isinstance(value, str):
        try:
            return int(value)
        except ValueError as error:
            raise ValueError(f"{source}: ожидается целое количество") from error
    raise ValueError(f"{source}: ожидается целое количество")


def _issue(value, source):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{source}: недопустимый выпуск")
    return value


def _factor(value, source):
    if value is None or value in ("UNKNOWN", ""):
        return None
    if type(value) is not int and not isinstance(value, (str, Fraction)):
        raise ValueError(f"{source}: множитель должен быть положительной точной дробью")
    try:
        factor = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"{source}: неверный множитель") from error
    if factor <= 0:
        raise ValueError(f"{source}: множитель должен быть положительным")
    return factor


def _calendar(rows):
    book = None
    dates = set()
    for row in rows:
        _require(row, {"year", "model", "date"}, "calendar")
        key = row["year"], row["model"]
        day = iso_day(row["date"], "calendar.date")
        if key[0] not in YEARS or key[1] not in MODELS or (book is not None and key != book):
            raise ValueError("calendar: нужен календарь одной книги")
        if day[:4] != key[0] and day != f"{int(key[0]) - 1}-12-31":
            raise ValueError(f"calendar: дата {day} не относится к старту {key[0]}")
        if day in dates:
            raise ValueError(f"calendar: повтор даты {day}")
        dates.add(day)
        book = key
    return book, dates


def _index(rows, dates, source, book):
    by_day = defaultdict(dict)
    is_fill = source == "fills"
    field = "qty" if is_fill else "split"
    keys = {"date", "issue", field} | ({"year", "model"} if is_fill else set())
    for row in rows:
        _require(row, keys, source)
        day = iso_day(row["date"], f"{source}.date")
        issue = _issue(row["issue"], f"{source}.issue")
        location = f"{source}/{day}/{issue}"
        if day not in dates:
            raise ValueError(f"{location}: дата вне переданного календаря")
        if is_fill and (row["year"], row["model"]) != book:
            raise ValueError(f"{location}: исполнение чужой книги")
        if issue in by_day[day]:
            raise ValueError(f"{location}: повтор выпуска на дате")
        value = integer(row[field], location) if is_fill else _factor(row[field], location)
        if is_fill and value == 0:
            raise ValueError(f"{location}: исполнение с нулевым количеством")
        by_day[day][issue] = value
    return by_day


def _units(prior, positions, blockers, splits):
    for issue, quantity in prior.items():
        if quantity is None:
            continue
        if issue not in splits:
            blockers[issue] = "NO_ACTION_COVERAGE"
        elif splits[issue] is None:
            blockers[issue] = "UNKNOWN_SPLIT"
        else:
            after = quantity * splits[issue]
            if after.denominator == 1:
                positions[issue] = after.numerator
                continue
            blockers[issue] = "FRACTIONAL_POSITION"
        positions[issue] = None


def _trade(positions, blockers, changes):
    for issue, qty in changes.items():
        before = positions.get(issue, 0)
        if before is None:
            continue
        after = before + qty
        if after < 0:
            positions[issue] = None
            blockers[issue] = "INSUFFICIENT_SHARES"
        elif after:
            positions[issue] = after
        else:
            positions.pop(issue)


def inventory(calendar, fills, actions):
    """Вернуть входящие и закрывающие количества без подстановки контрольных остатков"""
    if not all(isinstance(rows, list) for rows in (calendar, fills, actions)):
        raise ValueError("inventory: требуются списки calendar, fills и actions")
    book, dates = _calendar(calendar)
    by_fill = _index(fills, dates, "fills", book)
    by_split = _index(actions, dates, "actions", book)
    if book is None:
        return []
    year, model = book
    history, positions, blockers = [], {}, {}
    for day in sorted(dates):
        prior = dict(sorted(positions.items()))
        _units(prior, positions, blockers, by_split.get(day, {}))
        _trade(positions, blockers, by_fill.get(day, {}))
        history.append(dict(year=year, model=model, date=day, prior=prior,
                            positions=dict(sorted(positions.items())), blockers=dict(sorted(blockers.items()))))
    return history
