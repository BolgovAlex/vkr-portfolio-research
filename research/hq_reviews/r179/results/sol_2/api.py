"""Дневные оценки R67, срез на дату и просадки с точным переносом пика"""

from datetime import date
from fractions import Fraction

from r179 import feed


def _iso(day):
    feed.require(isinstance(day, str) and date.fromisoformat(day).isoformat() == day, "Дата оценки")
    return day


def _check_balance(balance):
    feed.require(isinstance(balance, feed.Balance), "Остаток на закрытии")
    _iso(balance.date)
    parts = balance.cash, balance.pending, balance.rights, balance.equity
    feed.require(
        all(type(value) in (int, Fraction) for value in (*parts, balance.nav))
        and balance.nav > 0 and sum(parts) == balance.nav,
        "Состав NAV",
    )
    return balance


def _opening(p):
    feed.require(
        isinstance(p, feed.Period) and isinstance(p.snap, feed.Snapshot)
        and p.book in tuple(feed.BOOKS) and p.signal in feed.SIGNALS,
        "Отрезок R67",
    )
    opening = _check_balance(p.snap.opening)
    feed.require(opening.date == p.signal, "Оценка на сигнале")
    return opening


def _closing(row):
    feed.require(isinstance(row, feed.Day), "Дневная строка")
    return _check_balance(row.closing)


def _line(p):
    opening = _opening(p)
    feed.require(isinstance(p.days, tuple), "Дневные ключи")
    closes = tuple(_closing(row) for row in p.days)
    expected = tuple(row.date for row in feed.period(p.book, p.signal).days)
    feed.require(closes and tuple(row.date for row in closes) == expected, "Пропуск, повтор или порядок закрытий")
    return (opening, *closes)


def _row(balance):
    return dict(
        date=balance.date, phase=feed.phase(balance.date),
        cash_usd=feed.fmt(balance.cash), pending_usd=feed.fmt(balance.pending),
        rights_usd=feed.fmt(balance.rights), equity_usd=feed.fmt(balance.equity),
        nav_usd=feed.fmt(balance.nav),
    )


def asof(p, day):
    """Вернуть точную оценку на имеющуюся дату по доступному префиксу"""
    day = _iso(day)
    opening = _opening(p)
    if day == opening.date:
        return _row(opening)

    i = feed.SIGNALS.index(p.signal)
    boundary = (feed.SIGNALS[1:] + (feed.END,))[i]
    feed.require(opening.date < day <= boundary and isinstance(p.days, tuple), "Дата вне отрезка")
    previous = opening.date
    for row in p.days:
        feed.require(isinstance(row, feed.Day) and isinstance(row.closing, feed.Balance), "Дневной ключ")
        current = _iso(row.date)
        if current > day:
            break
        feed.require(current > previous, "Повтор или порядок закрытий")
        balance = _closing(row)
        if current == day:
            return _row(balance)
        previous = current
    raise ValueError("На эту дату нет закрытия")


def _drawdown(line):
    peak = best_peak = trough = line[0]
    depth = Fraction(0)
    for balance in line[1:]:
        if balance.nav > peak.nav:
            peak = balance
        current = 1 - Fraction(balance.nav, peak.nav)
        if current > depth:
            depth, best_peak, trough = current, peak, balance
    return depth, best_peak.date, trough.date


def _present(line, drawdown):
    depth, peak, trough = drawdown
    minimum = min(line, key=lambda balance: balance.cash)
    return dict(
        opening=_row(line[0]), closing=_row(line[-1]), transitions=len(line) - 1,
        drawdown_bp=feed.fmt(depth * 10_000, 8), peak=peak, trough=trough,
        min_cash_usd=feed.fmt(minimum.cash), min_cash_date=minimum.date,
        rows=[_row(balance) for balance in line[1:]],
    )


def statement(p):
    """Оценка с локальным пиком от сигнала и без дублирования начальной строки"""
    line = _line(p)
    return _present(line, _drawdown(line))


def _year(book, periods):
    feed.require(
        tuple(p.signal for p in periods) == feed.SIGNALS and all(p.book == book for p in periods),
        "Годовые сигналы",
    )
    year = [periods[0].snap.opening]
    local = []
    for p in periods:
        opening = p.snap.opening
        feed.require(year[-1] == opening, "Перенос границы сигнала")
        span = (opening, *(day.closing for day in p.days))
        year.extend(span[1:])
        local.append((span, _drawdown(span)))

    archive_change = sum(
        day.price + day.earned - day.commission + day.unexplained for p in periods for day in p.days
    )
    feed.require(
        len(year) == len({row.date for row in year}) == 253
        and year[0].nav == 100_000 and year[-1].date == feed.END
        and year[-1].nav - year[0].nav == archive_change,
        "Календарь и изменение годового NAV",
    )

    drawdown = _drawdown(year)
    result = _present(year, drawdown)
    depth, peak, trough = drawdown
    span, (local_depth, local_peak, local_trough) = max(local, key=lambda item: item[1][0])
    at_trough = next(section for section, _ in local if trough <= section[-1].date)
    trough_balance = next(balance for balance in at_trough if balance.date == trough)
    within = max((balance for balance in at_trough if balance.date <= trough), key=lambda balance: balance.nav)
    same_day_depth = 1 - Fraction(trough_balance.nav, within.nav)
    result.update(
        change_usd=feed.fmt(archive_change),
        max_local_drawdown_bp=feed.fmt(local_depth * 10_000, 8),
        max_local_signal=span[0].date, max_local_peak=local_peak, max_local_trough=local_trough,
        excess_over_local_bp=feed.fmt((depth - local_depth) * 10_000, 8),
        at_annual_trough=dict(
            signal=at_trough[0].date, local_peak=within.date,
            local_drawdown_bp=feed.fmt(same_day_depth * 10_000, 8),
            carried_peak=peak < at_trough[0].date,
            extra_drawdown_bp=feed.fmt((depth - same_day_depth) * 10_000, 8),
        ),
    )
    return result


def study():
    cases = []
    books = {book: [] for book in feed.BOOKS}
    for p in feed.cases():
        cases.append(dict(book=p.book, signal=p.signal, result=statement(p)))
        books[p.book].append(p)
    return dict(cases=cases, annual={book: _year(book, periods) for book, periods in books.items()})
