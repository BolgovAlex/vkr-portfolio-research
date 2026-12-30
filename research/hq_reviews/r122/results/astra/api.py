"""Разложение изменения капитала одной книги на физическом срезе календаря"""

from datetime import date
from fractions import Fraction
from re import fullmatch

ZERO = Fraction(0)


def total(amounts):
    """Пустая сумма равна нулю, неполная сумма неизвестна"""
    result = ZERO
    for amount in amounts:
        if amount is None:
            return None
        result += amount
    return result


def _key(row, source):
    if not isinstance(row, dict):
        raise ValueError(f"{source}: row")

    def part(field):
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{source}: {field}")
        return value

    return part("year"), part("model"), part("date")


def _calendar(calendar):
    dates = {}
    book = None
    last = ""
    for row in calendar:
        year, model, day = _key(row, "calendar")
        try:
            canonical = date.fromisoformat(day).isoformat()
        except ValueError as exc:
            raise ValueError(f"calendar: date {day}") from exc
        if book is None:
            book = year, model
        if ((year, model) != book or model not in ("H", "B", "M")
                or not fullmatch(r"[0-9]{4}", year) or day != canonical or day <= last
                or (day[:4] != year and (last or int(day[:4]) != int(year) - 1))):
            raise ValueError(f"calendar: {year} {model} {day}")
        dates[day] = (year, model, day)
        last = day
    return dates


def _day(row, source, dates):
    key = _key(row, source)
    if dates.get(key[2]) != key:
        raise ValueError(f"{source}: unexpected {key}")
    return key[2]


def _daily(rows, source, dates):
    by_day = {}
    for row in rows:
        day = _day(row, source, dates)
        if day in by_day:
            raise ValueError(f"{source}: duplicate {day}")
        by_day[day] = row
    if len(by_day) != len(dates):
        raise ValueError(f"{source}: missing {min(dates.keys() - by_day.keys())}")
    return by_day


def _issue(issue, source):
    if not isinstance(issue, str) or not issue.strip() or issue == "UNKNOWN":
        raise ValueError(f"{source}: issue")
    return issue


def _amount(amount, field, signed=False):
    if amount is not None and (not isinstance(amount, Fraction)
                               or (not signed and amount < 0)):
        raise ValueError(f"{field}: {amount!r}")
    return amount


def _field(row, name):
    if name not in row:
        raise ValueError(f"states: missing {name}")
    return _amount(row[name], "states." + name, signed=name == "other")


def _money(raw, name):
    if raw in ("", "UNKNOWN"):
        return None
    if not isinstance(raw, str) or not fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw):
        raise ValueError(f"fills.{name}: {raw!r}")
    value = Fraction(raw)
    if name == "price" and value == 0:
        raise ValueError("fills.price: zero")
    return value


def transactions(dates, fills):
    """Номинал со знаком покупки и положительная комиссия по ключу исполнения"""
    trades = {day: {} for day in dates}
    first = next(iter(dates), None)
    for row in fills:
        day = _day(row, "fills", dates)
        issue = _issue(row.get("issue"), "fills")
        if day == first or issue in trades[day]:
            raise ValueError(f"fills: initial or duplicate {day} {issue}")
        qty = row.get("qty")
        if not isinstance(qty, str) or not fullmatch(r"[+-]?[0-9]+", qty) or int(qty) == 0:
            raise ValueError(f"fills.qty: {qty!r}")
        price = _money(row.get("price"), "price")
        fee = _money(row.get("fee"), "fee")
        trades[day][issue] = (None if price is None else int(qty) * price, fee)
    return trades


def difference(left, right):
    return None if left is None or right is None else left - right


def explain(calendar, valuations, states, fills):
    """Для каждой сессии отделить обмен денег на акции от изменения NAV"""
    dates = _calendar(calendar)
    marks = _daily(valuations, "valuations", dates)
    balances = _daily(states, "states", dates)
    trades = transactions(dates, fills)
    previous = {}
    prior_nav = None
    result = []
    for day, (year, model, _) in dates.items():
        values = marks[day].get("values")
        if not isinstance(values, dict):
            raise ValueError(f"valuations.values: {day}")
        nav = _field(balances[day], "nav")
        other = _field(balances[day], "other")
        weights = {}
        for issue, value in values.items():
            _issue(issue, "valuations")
            _amount(value, "valuations.values")
            weights[issue] = value / nav if value is not None and nav else None

        gain = costs = residual = ZERO
        contributions = {}
        if result:
            gain = difference(nav, prior_nav)
            deals = trades[day]
            costs = total(fee for _, fee in deals.values())
            for issue in sorted(previous.keys() | values.keys() | deals.keys()):
                change = difference(values.get(issue, ZERO), previous.get(issue, ZERO))
                nominal = deals.get(issue, (ZERO, ZERO))[0]
                contributions[issue] = difference(change, nominal)
            gross = total(contributions.values())
            residual = difference(gain, total((difference(gross, costs), other)))
        else:
            other = ZERO
        result.append(dict(year=year, model=model, date=day, gain=gain,
                           repricing=contributions, costs=costs, other=other,
                           residual=residual, weights=weights))
        previous, prior_nav = values, nav
    return result
