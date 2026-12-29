"""Начисления сохраненных количеств на интервале (start, end]."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction


KNOWN = "CONDITIONAL"
UNKNOWN = "UNKNOWN"
STOP = "STOP"
BOOKS = ("H", "B", "M")
PHASES = ("accrued", "paid", "available")
PERIOD = ("year", "period", "signal", "start", "end")
INTERVAL = ("year", "signal", "ordinal", "security_id")
R80_AMOUNTS = ("accrued_usd", "paid_by_exit_usd", "available_at_exit_open_usd")
R80_STATUSES = ("accrual_status", "payment_status", "availability_status")


class Refusal(ValueError):
    def __init__(self, key, reason):
        self.key = "/".join(map(str, key)) if isinstance(key, tuple) else str(key)
        self.reason = reason
        super().__init__(f"{self.key} {reason}")


def require(condition, key, reason):
    if not condition:
        raise Refusal(key, reason)


def integer(text, key):
    require(isinstance(text, str) and text.isascii() and text.isdecimal(),
            key, "EXPECTED_NONNEGATIVE_INTEGER")
    return int(text)


def decimal(text, key):
    if text == "":
        return None
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError, TypeError):
        raise Refusal(key, "INVALID_RATIONAL") from None


def day(text, key):
    try:
        actual = date.fromisoformat(text)
    except (ValueError, TypeError):
        raise Refusal(key, "INVALID_DATE") from None
    require(actual.isoformat() == text, key, "INVALID_DATE")


def period_key(row):
    return integer(row["year"], "year"), integer(row["period"], "period"), *(
        row[name] for name in PERIOD[2:]
    )


def interval_key(row):
    return integer(row["year"], "year"), row["signal"], integer(row["ordinal"], "ordinal"), row["security_id"]


def unique(rows, key, source):
    out = {}
    for row in rows:
        k = key(row)
        require(k not in out, (source, *k), "DUPLICATE_KEY")
        out[k] = row
    return out


def _flag(row, clock_name, clock_status, flag_name, end, included, key):
    clock = row[clock_name]
    status = row[clock_status]
    if clock:
        day(clock, key)
        require(status == KNOWN, key, "CLOCK_WITHOUT_CONDITIONAL_STATUS")
        flag = str(clock <= end)
    else:
        require(status in (UNKNOWN, "OUTSIDE"), key, "MISSING_CONDITIONAL_CLOCK")
        flag = "False" if status == "OUTSIDE" else ""
    if not included:
        flag = ""
    require(row[flag_name] == flag, key, "PAYMENT_FLAG_MISMATCH")
    return flag


@dataclass(frozen=True, slots=True)
class Event:
    day: str
    kind: str
    included: bool
    event_class: str
    status: str
    rate: Fraction | None
    scheduled: str
    close: str
    opening: str
    amounts: tuple


def parse_event(row, start, end):
    d, kind = row["event_date"], row["kind"]
    key = (*interval_key(row), d, kind)
    day(d, key)
    require((row["entry"], row["exit"]) == (start, end) and start <= d <= end, key, "EVENT_WINDOW_MISMATCH")
    included = start < d <= end
    require(row["eligibility"] == ("INCLUDED" if included else "EXCLUDED_ENTRY"),
            key, "WRONG_ENTITLEMENT_BOUNDARY")
    rate = decimal(row["cash_usd"], key)
    status = row["source_status"]
    require((status == KNOWN and rate is not None and rate >= 0)
            or (status in (STOP, UNKNOWN) and rate is None), key, "EVENT_STATUS_AMOUNT_CONFLICT")
    paid = _flag(row, "plan_close", "plan_close_status", "paid_by_exit", end, included, key)
    available = _flag(row, "available_open", "available_status", "available_by_exit_open", end, included, key)
    close, opening = row["plan_close"], row["available_open"]
    require((not close or d <= close) and (not opening or (close and close < opening))
            and (available != "True" or paid == "True"), key, "PAYMENT_CHRONOLOGY")
    if included:
        amounts = (rate, *(Fraction(0) if flag == "False" else rate if flag == "True" else None
                           for flag in (paid, available)))
    else:
        amounts = (Fraction(0),) * len(PHASES)
    return Event(d, kind, included, row["event_class"], status, rate, row["scheduled"], close, opening, amounts)


@dataclass(frozen=True, slots=True)
class Position:
    ordinal: int
    security_id: str
    quantity: tuple
    entry_cents: Fraction | None
    exit_cents: Fraction | None
    price_status: str
    source_status: str
    first_problem: str
    blockers: str
    amounts: tuple
    known_accrued: Fraction
    events: tuple

    @property
    def unresolved(self):
        return tuple(event for event in self.events if event.included and event.rate is None)


def parse_position(row, interval, event_rows, window, transitions):
    key = interval_key(row)
    start, end = window
    require((interval["entry"], interval["exit"]) == window
            and integer(interval["sessions_inclusive"], key) == transitions + 1,
            key, "R80_WINDOW_OR_SESSION_MISMATCH")
    fields = ("entry_cents", "exit_cents", "accrued_usd")
    values = tuple(decimal(row[name], key) for name in fields)
    require(row["status"] == interval["status"]
            and values == tuple(decimal(interval[name], key) for name in fields),
            key, "R80_POSITION_PROJECTION_MISMATCH")
    require(row["status"] in (KNOWN, UNKNOWN), key, "R80_NO_CLOSED_HORIZON")
    events = tuple(parse_event(e, start, end) for e in sorted(event_rows, key=lambda e: (e["event_date"], e["kind"])))
    observed = (sum(e.day == start for e in events), sum(e.day == end for e in events),
                sum(e.included for e in events))
    recorded = tuple(integer(interval[k], key) for k in ("entry_event_rows", "exit_event_rows", "entitled_event_rows"))
    require(observed == recorded, key, "R80_EVENT_COVERAGE_MISMATCH")
    amounts = tuple(decimal(interval[name], key) for name in R80_AMOUNTS)
    for i, status_field in enumerate(R80_STATUSES):
        reported = amounts[i]
        terms = [event.amounts[i] for event in events]
        status = interval[status_field]
        if status == KNOWN:
            require(None not in terms and reported == sum(terms, Fraction(0)),
                    key, "R80_EVENT_AMOUNT_MISMATCH_" + PHASES[i])
        else:
            require(status == UNKNOWN and reported is None, key, "R80_AMOUNT_STATUS_MISMATCH")
    en, ex, _ = values
    require(all(v is None or (v > 0 and v.denominator == 1) for v in (en, ex)), key, "INVALID_PRICE_CENTS")
    actual_return = decimal(row["outcome"], key)
    if row["status"] == KNOWN:
        require(en is not None and ex is not None and amounts[0] is not None
                and actual_return == (ex - en + 100 * amounts[0]) / en, key, "R80_OUTCOME_MISMATCH")
    else:
        require(actual_return is None, key, "R80_UNKNOWN_WITH_OUTCOME")
    q = tuple(integer(row[f"q_{m}"], key) for m in BOOKS)
    known = sum((e.amounts[0] for e in events if e.amounts[0] is not None), Fraction(0))
    return Position(key[2], key[-1], q, en, ex, interval["price_status"], row["status"], row["first_problem"],
                    interval["event_blockers"], amounts, known, events)


@dataclass(frozen=True, slots=True)
class Account:
    model: str
    nav: Fraction
    end_nav: Fraction
    exit_fee: Fraction
    positions: int
    transitions: int


@dataclass(frozen=True, slots=True)
class Period:
    key: tuple
    accounts: tuple
    positions: tuple


def parse_account(row, key):
    nav, end_nav, fee = (decimal(row[k], key) for k in ("nav_start_usd", "nav_end_usd", "exit_fee_usd"))
    require(nav is not None and end_nav is not None and nav > 0 and end_nav > 0
            and fee is not None and fee >= 0, key, "INVALID_NAV_OR_FEE")
    return Account(row["model"], nav, end_nav, fee, integer(row["positions"], key), integer(row["transitions"], key))


def assemble(accounts, positions, outside, intervals, events):
    active = unique(positions, interval_key, "positions")
    source = unique(intervals, interval_key, "intervals")
    by_leg = defaultdict(list)
    for key, row in unique(events, lambda e: (*interval_key(e), e["event_date"], e["kind"]), "events").items():
        require(key[:4] in active, key, "EVENT_WITHOUT_ACTIVE_WINDOW")
        by_leg[key[:4]].append(row)
    require(not outside, "outside", "OUTSIDE_POSITIONS_NOT_COVERED")
    require(active.keys() == {k for k, row in source.items() if row["status"] != "NO_HORIZON"},
            "positions/intervals", "R80_ACTIVE_ROSTER_MISMATCH")
    grouped = defaultdict(dict)
    for key, row in unique(accounts, lambda r: (*period_key(r), r["model"]), "accounts").items():
        grouped[key[:-1]][key[-1]] = parse_account(row, key)
    by_period = defaultdict(list)
    for row in active.values():
        by_period[period_key(row)].append(row)
    require(grouped.keys() == by_period.keys(), "periods", "ACCOUNT_POSITION_WINDOWS_MISMATCH")
    require([(yr, n) for yr, n, *_ in sorted(grouped)] ==
            [(yr, n) for yr in (2019, 2020, 2021) for n in range(1, 12)], "periods", "INCOMPLETE_PERIOD_GRID")
    result = []
    for key, book_index in sorted(grouped.items()):
        yr, n, signal, start, end = key
        for d in (signal, start, end):
            day(d, key)
        require(signal < start < end and start[:4] == end[:4] == str(yr), key, "PERIOD_CHRONOLOGY")
        require(set(book_index) == set(BOOKS), key, "INCOMPLETE_ACCOUNT_ROSTER")
        books = tuple(book_index[m] for m in BOOKS)
        transitions = books[0].transitions
        require(transitions > 0 and all(b.transitions == transitions for b in books), key, "ACCOUNT_SESSION_CONFLICT")
        if n > 1:
            prev = result[-1]
            require(prev.key[-1] == start and prev.key[2] < signal
                    and all(a.end_nav == b.nav for a, b in zip(prev.accounts, books, strict=True)),
                    key, "BROKEN_ACCOUNT_CHAIN")
        rows = sorted(by_period[key], key=lambda r: integer(r["ordinal"], key))
        require([integer(r["ordinal"], key) for r in rows] == list(range(1, 17))
                and len({r["security_id"] for r in rows}) == 16, key, "INCOMPLETE_POSITION_ROSTER")
        legs = []
        for row in rows:
            k = interval_key(row)
            legs.append(parse_position(row, source[k], by_leg[k], (start, end), transitions))
        require(all(book.positions == sum(pos.quantity[i] > 0 for pos in legs) for i, book in enumerate(books)),
                key, "POSITION_COUNT_MISMATCH")
        result.append(Period(key, books, tuple(legs)))
    return tuple(result)


def apply_quantity(quantity, rate):
    if quantity == 0:
        return Fraction(0)
    return None if rate is None else quantity * rate


def _sum_complete(terms):
    terms = tuple(terms)
    return None if None in terms else sum(terms, Fraction(0))


def book_rights(period, index):
    held = tuple(p for p in period.positions if p.quantity[index])
    values = tuple(_sum_complete(apply_quantity(p.quantity[index], p.amounts[i]) for p in held)
                   for i in range(len(PHASES)))
    known = sum((p.quantity[index] * p.known_accrued for p in held), Fraction(0))
    return values, known, sum(p.amounts[0] is None for p in held)


def price_move(period, index):
    return _sum_complete(None if p.entry_cents is None or p.exit_cents is None
                         else p.quantity[index] * (p.exit_cents - p.entry_cents) / 100
                         for p in period.positions if p.quantity[index])
