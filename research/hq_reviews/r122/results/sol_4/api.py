"""Допуск сохраненных исполнений и оценка позиций R122."""

from collections import Counter
from datetime import date
from fractions import Fraction
from re import fullmatch

FEE_RATE = Fraction(3, 10_000)


def _strings(row, fields, source):
    if not isinstance(row, dict) or any(not isinstance(row.get(field), str) for field in fields):
        raise ValueError(f"{source}: отсутствует обязательное строковое поле")
    return tuple(row[field] for field in fields)


def _integer(raw, source):
    if not fullmatch(r"[+-]?[0-9]+", raw):
        raise ValueError(f"{source}: ожидается целое число")
    return int(raw)


def _amount(raw, source):
    try:
        return Fraction(raw)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{source}: недопустимое число") from exc


def _issue(issue, source):
    if not isinstance(issue, str) or not issue:
        raise ValueError(f"{source}: отсутствует ключ выпуска")


def _calendar(calendar):
    days = {}
    book = previous = None
    for row in calendar:
        year, model, day = _strings(row, ("year", "model", "date"), "calendar")
        try:
            parsed = date.fromisoformat(day)
        except ValueError as exc:
            raise ValueError(f"calendar.date: неверная дата {day}") from exc
        if parsed.isoformat() != day or not year or not model:
            raise ValueError(f"calendar: неверный ключ {(year, model, day)}")
        if book is not None and (year, model) != book:
            raise ValueError(f"calendar: чужая книга {(year, model, day)}")
        if previous is not None and day <= previous:
            raise ValueError(f"calendar: повторная дата или нарушен порядок {day}")
        book, previous = (year, model), day
        days[day] = book
    return days


def _book_day(row, days, source):
    year, model, day = _strings(row, ("year", "model", "date"), source)
    if days.get(day) != (year, model):
        raise ValueError(f"{source}: чужая книга или дата {(year, model, day)}")
    return day


def _marks(rows, days):
    marks = {}
    for row in rows:
        day, issue, raw = _strings(row, ("date", "issue", "main"), "marks")
        _issue(issue, "marks.issue")
        key = day, issue
        if day not in days or key in marks:
            raise ValueError(f"marks: чужая дата или повторный ключ {key}")
        main = None if raw in ("", "UNKNOWN") else _amount(raw, "marks.main")
        if main is not None and main <= 0:
            raise ValueError(f"marks.main: требуется положительная цена {key}")
        marks[key] = main
    return marks


def _orders(orders, packets, days):
    sizes = {}
    for row in packets:
        day = _book_day(row, days, "packets")
        raw, = _strings(row, ("lines",), "packets")
        count = _integer(raw, "packets.lines")
        if day in sizes or count < 0:
            raise ValueError(f"packets: повторная дата или неверное число строк {day}")
        sizes[day] = count

    by_key = {}
    counts = Counter()
    for row in orders:
        day = _book_day(row, days, "orders")
        issue, raw_qty, raw_limit = _strings(row, ("issue", "qty", "limit"), "orders")
        _issue(issue, "orders.issue")
        key = day, issue
        if key in by_key or day not in sizes:
            raise ValueError(f"orders: повторный ключ или отсутствует пакет {key}")
        qty = _integer(raw_qty, "orders.qty")
        limit = _amount(raw_limit, "orders.limit")
        if not qty or limit <= 0:
            raise ValueError(f"orders: нулевое количество или неположительный лимит {key}")
        by_key[key] = qty, limit
        counts[day] += 1

    for day, expected in sizes.items():
        if expected != counts[day]:
            raise ValueError(f"packets.lines: {day} ожидается {expected}, в orders {counts[day]}")
    return by_key


def _fills(fills, expected, days):
    checked = {}
    for row in fills:
        day = _book_day(row, days, "fills")
        issue, raw_qty, raw_price, raw_fee = _strings(row, ("issue", "qty", "price", "fee"), "fills")
        _issue(issue, "fills.issue")
        key = day, issue
        if key in checked or key not in expected:
            raise ValueError(f"fills: повторный ключ или нет подачи на строго следующую сессию {key}")
        sent, limit = expected[key]
        qty = _integer(raw_qty, "fills.qty")
        price = _amount(raw_price, "fills.price")
        fee = _amount(raw_fee, "fills.fee")
        if qty * sent <= 0 or abs(qty) > abs(sent):
            raise ValueError(f"fills.qty: неверный знак или размер исполнения {key}")
        if price <= 0 or (qty > 0 and price > limit) or (qty < 0 and price < limit):
            raise ValueError(f"fills.price: цена неположительна или нарушает лимит {key}")
        if fee != abs(qty) * price * FEE_RATE:
            raise ValueError(f"fills.fee: комиссия отличается от 3 б.п. {key}")
        checked[key] = qty, price, fee
    return checked


def executions(calendar, orders, fills, packets, marks):
    """Вернуть по строке на подачу, связывая исполнение со следующей сессией."""
    days = _calendar(calendar)
    sessions = list(days)
    following = dict(zip(sessions, sessions[1:]))
    quotes = _marks(marks, days)
    requests = _orders(orders, packets, days)
    expected = {(following[day], issue): request for (day, issue), request in requests.items() if day in following}
    checked = _fills(fills, expected, days)

    result = []
    for day, issue in sorted(requests, key=lambda key: key[0]):
        year, model = days[day]
        execution = following.get(day)
        qty, price, fee = checked.get((execution, issue), (None, None, None))
        main = quotes.get((execution, issue))
        status = "RECORDED" if qty is not None else "NO_RECORD" if execution else "PENDING"
        result.append({
            "year": year, "model": model, "date": day, "issue": issue, "execution": execution,
            "qty": qty, "price": price, "fee": fee, "status": status,
            "mark_match": price == main if price is not None and main is not None else None,
        })
    return result


def value(calendar, inventory, marks):
    """Оценить каждую позицию на закрытии по основной отметке ее даты."""
    days = _calendar(calendar)
    quotes = _marks(marks, days)
    positions_by_day = {}
    for row in inventory:
        day = _book_day(row, days, "inventory")
        positions = row.get("positions")
        if day in positions_by_day or not isinstance(positions, dict):
            raise ValueError(f"inventory: повторная дата или отсутствуют positions {day}")
        positions_by_day[day] = positions

    result = []
    for day, (year, model) in days.items():
        if day not in positions_by_day:
            raise ValueError(f"inventory: отсутствует состояние на {day}")
        amounts = {}
        known = Fraction(0)
        for issue, qty in positions_by_day[day].items():
            _issue(issue, "inventory.positions")
            if qty is not None and (type(qty) is not int or qty < 0):
                raise ValueError(f"inventory.positions: неверное количество {(day, issue)}")
            main = quotes.get((day, issue))
            amount = Fraction(0) if qty == 0 else qty * main if qty is not None and main is not None else None
            amounts[issue] = amount
            if amount is not None:
                known += amount
        result.append({
            "year": year, "model": model, "date": day,
            "values": amounts, "stocks": None if None in amounts.values() else known,
        })
    return result
