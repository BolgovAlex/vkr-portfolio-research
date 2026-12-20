"""Дневной счет Sol 2 на заданных исполнениях и событиях R20."""
import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
import json
from pathlib import Path
import sys


BOOKS = ("H", "B", "M")
ORIGIN, END = "2019-12-31", "2020-02-03"
EXECUTION = {ORIGIN: "2020-01-02", "2020-01-31": END}
TRADE_KEY = ("model", "signal", "execution", "security_id")
MARK_KEY = ("book", "date", "security_id")
EVENT_KEY = ("model", "date", "security_id", "type", "origin")
ENTITLEMENT, PAYMENT = "dividend_entitlement", "dividend_payment"
CALENDAR = "calendar.csv"
FILLS = "archive_fills.csv"
MARKS = "marks.csv"
COST = "expected_cost.csv"
EVENTS = "expected_events.csv"
OUTPUT = "expected_daily.csv"
HEADER = ("book", "date", "archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
          "archive_equity_usd", "archive_nav_usd")
ZERO = Fraction(0)


class Rejected(Exception):
    def __init__(self, status, source, key, reason):
        self.detail = {"status": status, "source": source, "key": key, "reason": reason}
        super().__init__(reason)


def require(ok, source, key, reason, status="STOP"):
    if not ok:
        raise Rejected(status, source, key, reason)


def read_table(directory, name, key_fields, value_fields=()):
    path = directory / name
    header = (*key_fields, *value_fields)
    result = {}
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            require(tuple(next(rows, ())) == header, name, {"row": 1}, "unexpected_header")
            for row in rows:
                line = {"row": rows.line_num}
                require(len(row) == len(header), name, line, "wrong_number_of_fields")
                key = tuple(row[:len(key_fields)])
                describe = dict(zip(key_fields, key))
                require(all(x and x != "UNKNOWN" for x in key), name, {**line, **describe},
                        "unconfirmed_key", "UNKNOWN")
                require(all(x == x.strip() for x in key), name, {**line, **describe}, "invalid_key")
                require(key not in result, name, describe, "duplicate_key")
                result[key] = tuple(row[len(key_fields):])
    except FileNotFoundError as exc:
        raise Rejected("UNKNOWN", name, {}, "missing_input_file") from exc
    except (csv.Error, UnicodeError) as exc:
        raise Rejected("STOP", name, {"row": rows.line_num}, "invalid_csv") from exc
    except OSError as exc:
        raise Rejected("STOP", name, {}, "input_read_failed") from exc
    return result


def read_calendar(directory):
    dates = sorted(key[0] for key in read_table(directory, CALENDAR, ("date",)))
    for day in dates:
        try:
            canon = date.fromisoformat(day).isoformat()
        except ValueError as exc:
            raise Rejected("STOP", CALENDAR, {"date": day}, "invalid_date") from exc
        require(canon == day and ORIGIN <= day <= END, CALENDAR, {"date": day}, "date_outside_window")
    for day in (ORIGIN, END, *EXECUTION, *EXECUTION.values()):
        require(day in dates, CALENDAR, {"date": day}, "missing_required_session", "UNKNOWN")
    require(len(dates) == 23, CALENDAR, {"first": ORIGIN, "last": END}, "incomplete_calendar",
            "UNKNOWN" if len(dates) < 23 else "STOP")
    next_date = dict(zip(dates, dates[1:]))
    for signal, day in EXECUTION.items():
        require(next_date.get(signal) == day, CALENDAR, {"signal": signal, "execution": day},
                "execution_not_next_session")
    return dates


def exact(text, source, key, name):
    require(text.strip() not in ("", "UNKNOWN"), source, {**key, "field": name}, "missing_value", "UNKNOWN")
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise Rejected("STOP", source, {**key, "field": name}, "invalid_exact_number") from exc


def index_trades(directory):
    fills = read_table(directory, FILLS, TRADE_KEY, ("archived_fill", "fill_price_usd"))
    fees = read_table(directory, COST, TRADE_KEY, ("commission_usd",))
    unexpected = fees.keys() - fills.keys()
    if unexpected:
        raise Rejected("STOP", COST, dict(zip(TRADE_KEY, min(unexpected))), "commission_without_fill")
    missing = fills.keys() - fees.keys()
    if missing:
        raise Rejected("UNKNOWN", COST, dict(zip(TRADE_KEY, min(missing))), "missing_commission")
    trades = defaultdict(list)
    for k, (quantity, price) in sorted(fills.items()):
        book, signal, day, _ = k
        key = dict(zip(TRADE_KEY, k))
        require(book in BOOKS and EXECUTION.get(signal) == day, FILLS, key, "fill_outside_book_or_packet")
        trades[book, day].append((key, quantity, price, fees[k][0]))
    return trades


def index_marks(directory, dates):
    priced = defaultdict(dict)
    for (book, day, sid), (price,) in read_table(directory, MARKS, MARK_KEY, ("mark_usd",)).items():
        key = {"book": book, "date": day, "security_id": sid}
        require(book in BOOKS and day in dates, MARKS, key, "mark_outside_book_or_calendar")
        priced[book, day][sid] = price
    return priced


def index_events(directory, dates):
    events = defaultdict(lambda: {ENTITLEMENT: [], PAYMENT: []})
    for k, (amount,) in sorted(read_table(directory, EVENTS, EVENT_KEY, ("amount_usd",)).items()):
        book, day, sid, kind, origin = k
        key = dict(zip(EVENT_KEY, k))
        require(book in BOOKS and day in dates and day != ORIGIN and origin in dates, EVENTS, key,
                "event_outside_book_or_calendar")
        require(kind in (ENTITLEMENT, PAYMENT), EVENTS, key, "unsupported_event")
        require(origin == day if kind == ENTITLEMENT else origin <= day, EVENTS, key, "invalid_event_origin")
        events[book, day][kind].append((key, (sid, origin), amount))
    return events


@dataclass
class Account:
    settled: Fraction = Fraction(100000)
    pending: Fraction = ZERO
    held: dict = field(default_factory=dict)
    claims: dict = field(default_factory=dict)
    paid: set = field(default_factory=set)

    def accrue(self, events):
        for key, right, value in events:
            amount = exact(value, EVENTS, key, "amount_usd")
            require(amount > 0, EVENTS, key, "nonpositive_dividend")
            require(self.held.get(right[0], 0) > 0, EVENTS, key, "no_position_before_ex")
            self.claims[right] = amount

    def execute(self, trades):
        for key, quantity, price, fee in trades:
            shares = exact(quantity, FILLS, key, "archived_fill")
            require(shares.denominator == 1, FILLS, key, "nonintegral_quantity")
            commission = exact(fee, COST, key, "commission_usd")
            require(commission >= 0, COST, key, "negative_commission")
            if not shares:
                require(commission == 0, COST, key, "commission_without_execution")
                continue
            fill_price = exact(price, FILLS, key, "fill_price_usd")
            require(fill_price > 0, FILLS, key, "nonpositive_execution_price")
            sid = key["security_id"]
            units = self.held.get(sid, 0) + shares.numerator
            require(units >= 0, FILLS, key, "sale_exceeds_held_shares")
            gross = abs(shares) * fill_price
            if shares > 0:
                spend = gross + commission
                require(self.settled >= spend, FILLS, key, "insufficient_settled_cash_before_payments")
                self.settled -= spend
            else:
                net = gross - commission
                require(net >= 0, COST, key, "negative_net_sale")
                self.pending += net
            if units:
                self.held[sid] = units
            else:
                self.held.pop(sid, None)

    def pay(self, events):
        for key, right, value in events:
            require(right not in self.paid, EVENTS, key, "dividend_paid_twice")
            require(right in self.claims, EVENTS, key, "dividend_without_entitlement")
            amount = exact(value, EVENTS, key, "amount_usd")
            require(amount == self.claims[right], EVENTS, key, "dividend_payment_amount_mismatch")
            self.settled += self.claims.pop(right)
            self.paid.add(right)

    def close(self, book, day, marks):
        missing = self.held.keys() - marks.keys()
        if missing:
            key = {"book": book, "date": day, "security_id": min(missing)}
            raise Rejected("UNKNOWN", MARKS, key, "missing_dated_close")
        extra = marks.keys() - self.held.keys()
        if extra:
            key = {"book": book, "date": day, "security_id": min(extra)}
            raise Rejected("STOP", MARKS, key, "mark_without_held_position")
        equity = ZERO
        for sid, units in sorted(self.held.items()):
            key = {"book": book, "date": day, "security_id": sid}
            price = exact(marks[sid], MARKS, key, "mark_usd")
            require(price > 0, MARKS, key, "nonpositive_close")
            equity += units * price
        rights = sum(self.claims.values(), ZERO)
        nav = self.settled + self.pending + rights + equity
        return book, day, self.settled, self.pending, rights, equity, nav


def reconstruct(directory):
    dates = read_calendar(directory)
    trades = index_trades(directory)
    marks = index_marks(directory, dates)
    events = index_events(directory, dates)
    accounts = {book: Account() for book in BOOKS}
    result = []
    for day in dates:
        for book, account in accounts.items():
            key = book, day
            daily_events = events.get(key, {})
            account.accrue(daily_events.get(ENTITLEMENT, ()))
            account.execute(trades.get(key, ()))
            account.pay(daily_events.get(PAYMENT, ()))
            result.append(account.close(book, day, marks.get(key, {})))
    return result


def amount_text(value):
    """Конечные дроби вывести в десятичной записи, остальные в виде p/q."""
    rest = value.denominator
    digits = []
    for p in (2, 5):
        count = 0
        while rest % p == 0:
            rest //= p
            count += 1
        digits.append(count)
    if rest != 1:
        return str(value)
    places = max(digits)
    if not places:
        return str(value.numerator)
    scaled = abs(value.numerator) * 10 ** places // value.denominator
    whole, part = divmod(scaled, 10 ** places)
    sign = "-" if value < 0 else ""
    return f"{sign}{whole}.{part:0{places}d}"


def report_rejection(detail, directory=None):
    line = json.dumps(detail, ensure_ascii=False)
    print(line, file=sys.stderr)
    if directory is not None:
        try:
            (directory / "diagnostic.json").write_text(line + "\n", encoding="utf-8")
        except OSError:
            return 2
    return 1


def write_output(directory, rows):
    temp = directory / ("." + OUTPUT)
    with temp.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(HEADER)
        for book, day, *amounts in rows:
            writer.writerow((book, day, *(amount_text(value) for value in amounts)))
    temp.rename(directory / OUTPUT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.mkdir(parents=True)
    except OSError:
        return report_rejection({"status": "STOP", "source": "output", "key": {},
                                 "reason": "new_output_directory_required"})
    try:
        rows = reconstruct(args.input)
    except Rejected as exc:
        return report_rejection(exc.detail, args.output)
    try:
        write_output(args.output, rows)
    except OSError:
        return report_rejection({"status": "STOP", "source": OUTPUT, "key": {},
                                 "reason": "output_write_failed"}, args.output)
    print(f"PASS {OUTPUT} {len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
