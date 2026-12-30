"""Подтвержденные фазы и предел наблюдаемости сохраненных книг."""

import csv
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction

from api import address, day, positive

END = "2021-12-31"


@dataclass(frozen=True)
class Need:
    version: str
    year: int
    model: str
    phase: str
    issue: int
    date: str
    quantity: int
    native_cents: int | None = None
    limit_cents: int | None = None
    signal: str = ""

    @property
    def key(self):
        return self.issue, self.date


def records(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def _unique(rows, fields):
    seen = set()
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in seen:
            raise ValueError(f"STOP повтор строки {key}")
        seen.add(key)


def _date(raw):
    date = day(raw)
    if date > END:
        raise ValueError("STOP дата после допуска")
    return date


def _quantity(raw):
    value = int(raw)
    if value < 0:
        raise ValueError("STOP отрицательный остаток")
    return value


def _cents(raw, dollars=False):
    if raw in ("", "UNKNOWN"):
        return None
    amount = positive(raw) if dollars else Fraction(int(raw), 100)
    if amount is None:
        return None
    value = 100 * amount
    if value.denominator != 1 or value <= 0:
        raise ValueError("STOP ожидается положительное целое число центов")
    return value.numerator


def _limit_pass(price, limit, quantity):
    return price <= limit if quantity > 0 else price >= limit


def _valid_fill(sent, filled, price, limit):
    return (
        sent * filled > 0 and abs(filled) <= abs(sent)
        and price is not None and limit is not None and _limit_pass(price, limit, sent)
    )


def r68(folder):
    version, year = "R68", 2020
    lots = records(folder, "r68_lots")
    orders = records(folder, "r68_orders")
    dividends = records(folder, "r68_dividends")
    _unique(lots, ("model", "date", "issue"))
    _unique(orders, ("model", "signal", "issue"))
    _unique(dividends, ("model", "date", "kind", "issue", "origin"))
    needs, pending = [], []
    lot_index = {}
    batches = {}
    zero_prior_origins = set()
    counts = Counter()
    for row in lots:
        issue, date = address(row)
        _date(date)
        book = row["model"]
        lot_index[book, issue, date] = row
        closing = _quantity(row["current"])
        if closing:
            needs.append(Need(version, year, book, "POSITION_CLOSE", issue, date, closing, _cents(row["close_cents"])))

    for row in orders:
        issue, signal = address(row, "signal")
        _date(signal)
        execution = _date(row["execution"])
        book = row["model"]
        if execution <= signal or batches.setdefault((book, signal), execution) != execution:
            raise ValueError("STOP противоречивая дата партии R68")
        sent, fill = int(row["sent"]), int(row["filled"])
        limit = _cents(row["limit_cents"])
        close = _cents(row["close_cents"])
        if sent:
            needs.extend((
                Need(version, year, book, "ORDER_SIGNAL", issue, signal, sent, limit_cents=limit, signal=signal),
                Need(version, year, book, "ORDER_CHECK", issue, execution, sent, close, limit, signal),
            ))
        if not fill:
            counts["orders_without_fill"] += bool(sent)
            continue
        if _valid_fill(sent, fill, close, limit):
            counts["verified_fills"] += 1
            needs.append(Need(version, year, book, "FILL", issue, execution, fill, close, limit))
        else:
            pending.append((Need(version, year, book, "FILL", issue, execution, fill), "FILL_LINK_OR_LIMIT_UNKNOWN"))

    for row in dividends:
        _date(row["date"])
        if row["kind"] != "earned":
            continue
        issue, origin = address(row, "origin")
        _date(origin)
        book = row["model"]
        prior = _quantity(row["prior"])
        if not prior:
            zero_prior_origins.add((issue, origin))
            continue
        lot = lot_index.get((book, issue, origin))
        ref = Need(version, year, book, "EARNED_RIGHT", issue, origin, prior)
        if origin == row["date"] and lot is not None and _quantity(lot["prior"]) == prior:
            needs.append(ref)
        else:
            pending.append((ref, "ORIGIN_OR_PRIOR_UNKNOWN"))
    counts["batches"] = len(batches)
    return needs, pending, counts, zero_prior_origins


def _calendar(rows):
    _unique(rows, ("year", "model", "date"))
    calendars = defaultdict(list)
    counts = {}
    for row in rows:
        book = int(row["year"]), row["model"]
        date = _date(row["date"])
        calendars[book].append(date)
        counts[book, date] = _quantity(row["position_count"])
    return {book: sorted(dates) for book, dates in calendars.items()}, counts


def r70(folder):
    version = "R70"
    calendars, counts = _calendar(records(folder, "r70_daily"))
    orders = records(folder, "r70_orders")
    fills = records(folder, "r70_fills")
    positions = records(folder, "r70_positions")
    _unique(orders, ("year", "model", "date", "ordinal"))
    _unique(fills, ("year", "model", "date", "ordinal"))
    _unique(positions, ("year", "model", "signal", "issue"))
    positive_positions = defaultdict(list)
    signals = {
        ((int(row["year"]), row["model"]), _date(row["date"])) for row in orders
    }
    for row in positions:
        issue, signal = address(row, "signal")
        book = int(row["year"]), row["model"]
        signals.add((book, _date(signal)))
        position = _quantity(row["position"])
        if position:
            positive_positions[book, signal].append((issue, position))

    verified_signals = {
        key for key in signals if len(positive_positions[key]) == counts.get(key)
    }
    needs, pending = [], []
    for ((year, model), signal), entries in positive_positions.items():
        for issue, position in entries:
            ref = Need(version, year, model, "POSITION_SIGNAL", issue, signal, position)
            if ((year, model), signal) in verified_signals:
                needs.append(ref)
            else:
                pending.append((ref, "INCOMPLETE_SIGNAL_POSITIONS"))

    order_map = defaultdict(list)
    checks = Counter(
        signals=len(signals),
        signals_verified=len(verified_signals),
        signals_unknown=len(signals - verified_signals),
    )
    for row in orders:
        issue, signal = address(row)
        book = int(row["year"]), row["model"]
        quantity = int(row["field_2"])
        limit = _cents(row["field_3"], dollars=True)
        if not quantity:
            continue
        ref = Need(version, *book, "ORDER_SIGNAL", issue, signal, quantity, limit_cents=limit, signal=signal)
        needs.append(ref)
        dates = calendars.get(book, [])
        next_index = bisect_right(dates, signal)
        if (book, signal) not in counts or next_index == len(dates):
            checks["unknown_next_session"] += 1
            pending.append((ref, "NEXT_SESSION_UNKNOWN"))
            continue
        following = dates[next_index]
        check = Need(version, *book, "ORDER_CHECK", issue, following, quantity, limit_cents=limit, signal=signal)
        order_map[book, issue, following].append(check)
        needs.append(check)

    fill_candidates = defaultdict(list)
    for row in fills:
        issue, date = address(row)
        book = int(row["year"]), row["model"]
        candidate = Need(version, *book, "FILL", issue, _date(date), int(row["field_3"]), _cents(row["field_4"], dollars=True))
        fill_candidates[book, issue, date].append(candidate)

    for key, candidates in fill_candidates.items():
        linked = order_map.get(key, [])
        if len(linked) == 1 and len(candidates) == 1:
            order, fill = linked[0], candidates[0]
            if _valid_fill(order.quantity, fill.quantity, fill.native_cents, order.limit_cents):
                needs.append(fill)
                checks["verified_fills"] += 1
                checks["full_quantities"] += fill.quantity == order.quantity
                continue
        pending.extend((fill, "FILL_LINK_OR_LIMIT_UNKNOWN") for fill in candidates)

    checks["orders_without_fill"] = sum(len(found) for key, found in order_map.items() if key not in fill_candidates)
    unknown_holdings = defaultdict(list)
    for (book, date), number in counts.items():
        if number and (book, date) not in verified_signals:
            unknown_holdings[date].append(book)
    return needs, pending, checks, unknown_holdings
