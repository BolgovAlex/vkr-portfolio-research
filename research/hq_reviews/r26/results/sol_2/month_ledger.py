"""Дневной счет с точными платежами и переносимой очередью расчетов"""

from bisect import bisect_right
from dataclasses import asdict, dataclass, fields
from datetime import date
from fractions import Fraction
from hashlib import sha256
import json


ON = "first_open_on_or_after"
AFTER = "first_open_strictly_after"
MODES = (ON, AFTER)
RATE = Fraction(3, 10_000)
ZERO = Fraction(0)
ENTITLEMENT = "dividend_entitlement"
PAYMENT = "dividend_payment"

STATE_FIELDS = ("model", "signal", "nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
HOLDING_FIELDS = ("model", "signal", "security_id", "held_shares", "mark_usd")
DAILY_FIELDS = ("book", "date", "archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
                "archive_equity_usd", "archive_nav_usd")


class LedgerError(ValueError):
    def __init__(self, status, action, reason, **key):
        super().__init__(reason)
        self.issue = {"status": status, "action": action, "reason": reason, **key}


def require(ok, action, reason, status="STOP", **key):
    if not ok:
        raise LedgerError(status, action, reason, **key)


def valid_day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def money(value):
    if isinstance(value, (bool, float)):
        raise ValueError("money_must_be_exact")
    return Fraction(value)


def text(value):
    if value is None:
        return ""
    if not isinstance(value, Fraction):
        return str(value)
    n, d = abs(value.numerator), value.denominator
    whole, remainder = divmod(n, d)
    digits = []
    remaining = d
    for prime in (2, 5):
        while remaining % prime == 0:
            remaining //= prime
    if remaining != 1:
        return str(value)
    while remainder:
        digit, remainder = divmod(remainder * 10, d)
        digits.append(str(digit))
    sign = "-" if value < 0 else ""
    return sign + str(whole) + ("." + "".join(digits) if digits else "")


@dataclass(frozen=True)
class Settlement:
    due: str | None
    on: str | None
    after: str | None

    def opening(self, mode):
        return self.on if mode == ON else self.after


@dataclass(frozen=True)
class Calendar:
    sessions: tuple[str, ...]
    by_sale: dict[str, Settlement]

    def next_open(self, as_of):
        i = bisect_right(self.sessions, as_of)
        return self.sessions[i] if i < len(self.sessions) else None

    def rule(self, sale_date):
        return self.by_sale.get(sale_date, Settlement(None, None, None))


@dataclass(frozen=True)
class Trade:
    model: str
    signal: str
    execution: str
    security_id: str
    submitted: int
    shares: int
    price: Fraction | None
    fee: Fraction
    limit: Fraction

    @property
    def key(self):
        return self.signal, self.security_id


@dataclass(frozen=True)
class Event:
    model: str
    date: str
    security_id: str
    type: str
    origin: str
    amount: Fraction
    planned: str | None = None
    per_share: Fraction | None = None

    @property
    def key(self):
        return self.security_id, self.origin


@dataclass(frozen=True)
class Right:
    security_id: str
    origin: str
    planned: str
    amount: Fraction

    @property
    def key(self):
        return self.security_id, self.origin


@dataclass(frozen=True)
class Sale:
    security_id: str
    signal: str
    execution: str
    due: str | None
    release: str | None
    net: Fraction

    @property
    def key(self):
        return self.signal, self.security_id


@dataclass(frozen=True)
class State:
    model: str
    as_of: str
    mode: str
    cash: Fraction
    positions: tuple[tuple[str, int], ...]
    rights: tuple[Right, ...] = ()
    queue: tuple[Sale, ...] = ()
    applied_orders: tuple[tuple[str, str], ...] = ()
    paid_rights: tuple[tuple[str, str], ...] = ()
    complete: bool = True


@dataclass(frozen=True)
class Session:
    date: str
    fills: tuple[Trade, ...]
    events: tuple[Event, ...]
    closes: dict[str, Fraction]
    certified: bool
    off_session_payments: tuple[Event, ...] = ()


@dataclass(frozen=True)
class Daily:
    model: str
    date: str
    settled: Fraction
    unsettled: Fraction
    rights: Fraction
    equity: Fraction

    @property
    def nav(self):
        return self.settled + self.unsettled + self.rights + self.equity

    def row(self):
        return dict(zip(DAILY_FIELDS, (self.model, self.date, self.settled, self.unsettled,
                                       self.rights, self.equity, self.nav)))


@dataclass(frozen=True)
class DayResult:
    state: State
    valuation: Daily
    released: tuple[Sale, ...]
    issues: tuple[dict, ...]


def validate(state, calendar=None):
    k = dict(model=state.model, date=state.as_of)
    require(state.complete is True, "checkpoint", "incomplete_positions", "UNKNOWN", **k)
    require(state.model in ("H", "B", "M") and state.mode in MODES and
            valid_day(state.as_of) and state.cash >= 0, "checkpoint", "invalid_state", **k)
    require(len(dict(state.positions)) == len(state.positions) and
            all(sid and type(q) is int and q > 0 for sid, q in state.positions),
            "checkpoint", "invalid_positions", **k)
    paid = set(state.paid_rights)
    orders = set(state.applied_orders)
    require(len(paid) == len(state.paid_rights) and len(orders) == len(state.applied_orders) and
            all(sid and valid_day(origin) and origin <= state.as_of for sid, origin in paid) and
            all(sid and valid_day(signal) and signal < state.as_of for signal, sid in orders),
            "checkpoint", "invalid_posted_keys", **k)
    require(len({r.key for r in state.rights}) == len(state.rights) and
            len({s.key for s in state.queue}) == len(state.queue), "checkpoint", "duplicate_obligation", **k)
    for r in state.rights:
        require(r.security_id and valid_day(r.origin) and valid_day(r.planned) and r.origin <= state.as_of and
                r.planned > state.as_of and r.amount >= 0 and r.key not in paid,
                "checkpoint", "invalid_open_right", security_id=r.security_id, origin=r.origin, **k)
    for s in state.queue:
        key = dict(**k, signal=s.signal, security_id=s.security_id)
        require(s.key in orders and valid_day(s.execution) and s.signal < s.execution <= state.as_of and
                s.net >= 0 and (s.due is None or valid_day(s.due) and s.due > s.execution) and
                (s.release is None or valid_day(s.release) and s.release > state.as_of and
                 s.due is not None and (s.release >= s.due if state.mode == ON else s.release > s.due)),
                "checkpoint", "invalid_sale_queue", **key)
        if calendar is not None:
            rule = calendar.rule(s.execution)
            require(s.execution in calendar.sessions and (s.due, s.release) == (rule.due, rule.opening(state.mode)),
                    "checkpoint", "settlement_changed_since_snapshot", **key)


def initial(model, signal, mode, cash, positions):
    """Начальный остаток с явно подтвержденной полной книгой позиций"""
    state = State(model, signal, mode, money(cash), tuple(sorted(positions.items())))
    validate(state)
    return state


def measure(state, closes):
    equity = ZERO
    for sid, q in state.positions:
        price = closes.get(sid)
        require(price is not None and money(price) > 0, "valuation", "unproved_close", "UNKNOWN",
                model=state.model, date=state.as_of, security_id=sid)
        equity += q * money(price)
    return Daily(state.model, state.as_of, state.cash, sum((s.net for s in state.queue), ZERO),
                 sum((r.amount for r in state.rights), ZERO), equity)


def payload_hash(payload):
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def snapshot(state):
    """Снимок в формате JSON с точными суммами и списками проведенных ключей"""
    validate(state)
    data = asdict(state)
    data["cash"] = str(state.cash)
    data["rights"] = [{**asdict(r), "amount": str(r.amount)} for r in state.rights]
    data["queue"] = [{**asdict(s), "net": str(s.net)} for s in state.queue]
    payload = {"version": 1, **data}
    return {**payload, "sha256": payload_hash(payload)}


def restore(snap, calendar, *, expected_sha256=None):
    require(snap.get("version") == 1, "checkpoint", "snapshot_version")
    payload = {key: value for key, value in snap.items() if key != "sha256"}
    require(set(payload) == {"version"} | {field.name for field in fields(State)}, "checkpoint", "snapshot_fields")
    digest = payload_hash(payload)
    require(digest == snap.get("sha256") and (expected_sha256 is None or digest == expected_sha256),
            "checkpoint", "snapshot_hash_mismatch")
    try:
        state = State(
            snap["model"], snap["as_of"], snap["mode"], money(snap["cash"]),
            tuple(tuple(row) for row in snap["positions"]),
            tuple(Right(**{**r, "amount": money(r["amount"])}) for r in snap["rights"]),
            tuple(Sale(**{**s, "net": money(s["net"])}) for s in snap["queue"]),
            tuple(tuple(k) for k in snap["applied_orders"]), tuple(tuple(k) for k in snap["paid_rights"]),
            snap["complete"],
        )
    except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        raise LedgerError("STOP", "checkpoint", "malformed_snapshot") from exc
    validate(state, calendar)
    return state


def signal_rows(state, active, marks, close_valuation):
    """Готовые заголовки R25, цены по своему сигналу, позиции из счета"""
    daily = measure(state, marks)
    require(daily == close_valuation, "next_signal", "signal_marks_disagree_with_close",
            model=state.model, signal=state.as_of)
    pairs = dict(state.positions)
    rows = []
    for sid in sorted(set(active) | set(pairs)):
        price = marks.get(sid)
        require(price is not None and money(price) > 0, "next_signal", "missing_signal_mark", "UNKNOWN",
                model=state.model, signal=state.as_of, security_id=sid)
        rows.append(dict(zip(HOLDING_FIELDS, (state.model, state.as_of, sid, pairs.get(sid, 0), money(price)))))
    return dict(zip(STATE_FIELDS, (state.model, state.as_of, daily.nav, daily.settled, daily.unsettled, daily.rights))), rows


def pay(item, opened, paid, model):
    key = dict(model=model, date=item.date, security_id=item.security_id, origin=item.origin)
    require(item.model == model and item.type == PAYMENT and item.key not in paid,
            "dividend_payment", "invalid_or_repeated_payment", **key)
    right = opened.get(item.key)
    require(right is not None, "dividend_payment", "payment_without_open_right", **key)
    require(item.date == right.planned and money(item.amount) == right.amount,
            "dividend_payment", "payment_date_or_amount", **key)
    del opened[item.key]
    paid.add(item.key)
    return right.amount


def advance(state, calendar, day):
    """Провести одну следующую сессию атомарно и вернуть ее счет"""
    validate(state, calendar)
    k = dict(model=state.model, date=day.date)
    require(valid_day(day.date) and calendar.next_open(state.as_of) == day.date,
            "session", "nonconsecutive_or_replayed_session", **k)
    require(day.certified is True, "session", "unproved_session_inputs", "UNKNOWN", **k)
    positions = dict(state.positions)
    opened = {r.key: r for r in state.rights}
    paid = set(state.paid_rights)
    applied = set(state.applied_orders)
    released = [s for s in state.queue if s.release == day.date]
    queue = [s for s in state.queue if s.release != day.date]
    cash_open = state.cash + sum((s.net for s in released), ZERO)
    for item in sorted(day.off_session_payments, key=lambda x: (x.date, x.key)):
        require(valid_day(item.date) and state.as_of < item.date < day.date, "dividend_payment",
                "payment_outside_opening_interval", model=state.model, date=item.date, security_id=item.security_id)
        cash_open += pay(item, opened, paid, state.model)
    for right in opened.values():
        require(right.planned >= day.date, "dividend_payment", "unproved_due_payment", "UNKNOWN",
                security_id=right.security_id, origin=right.origin, **k)
    problems, payments = [], {}
    for item in day.events:
        ek = dict(**k, security_id=item.security_id, origin=item.origin)
        require(item.model == state.model and item.date == day.date and item.security_id and
                valid_day(item.origin) and item.origin <= day.date and money(item.amount) >= 0,
                "dividend", "event_key_or_amount", **ek)
        require(item.key not in paid, "dividend", "right_already_paid", **ek)
        if item.type == ENTITLEMENT:
            require(item.key not in opened and item.origin == day.date, "dividend", "duplicate_or_wrong_origin", **ek)
            require(item.planned is not None and item.per_share is not None, "dividend", "missing_terms", "UNKNOWN", **ek)
            require(valid_day(item.planned) and item.planned >= item.origin and money(item.per_share) >= 0 and
                    money(item.amount) == positions.get(item.security_id, 0) * money(item.per_share),
                    "dividend", "amount_does_not_match_pretrade_shares", **ek)
            opened[item.key] = Right(item.security_id, item.origin, item.planned, money(item.amount))
        else:
            require(item.type == PAYMENT and item.key not in payments, "dividend", "invalid_or_repeated_payment", **ek)
            payments[item.key] = item

    spending = ZERO
    filled_ids = set()
    for item in day.fills:
        tk = dict(**k, signal=item.signal, security_id=item.security_id)
        require(item.model == state.model and item.execution == day.date and valid_day(item.signal) and
                item.signal <= state.as_of and item.security_id, "execution", "trade_key", **tk)
        require(item.key not in applied and item.security_id not in filled_ids,
                "execution", "duplicate_trade", **tk)
        applied.add(item.key)
        filled_ids.add(item.security_id)
        require(type(item.submitted) is int and item.submitted != 0 and type(item.shares) is int and
                item.shares in (0, item.submitted) and money(item.limit) > 0, "execution", "wrong_fill_quantity_or_limit", **tk)
        if item.shares == 0:
            require(money(item.fee) == 0, "execution", "fee_without_fill", **tk)
            continue
        require(item.price is not None and money(item.price) > 0, "execution", "unproved_fill_price", "UNKNOWN", **tk)
        price = money(item.price)
        gross = abs(item.shares) * price
        fee = money(item.fee)
        require(fee == RATE * gross, "execution", "wrong_commission", **tk)
        buy = item.shares > 0
        require(price <= money(item.limit) if buy else price >= money(item.limit), "execution", "fill_outside_limit", **tk)
        remaining = positions.get(item.security_id, 0) + item.shares
        require(remaining >= 0, "execution", "sale_exceeds_held_shares", **tk)
        if remaining:
            positions[item.security_id] = remaining
        else:
            positions.pop(item.security_id, None)
        if buy:
            spending += gross + fee
        else:
            rule = calendar.rule(day.date)
            release = rule.opening(state.mode)
            queue.append(Sale(item.security_id, item.signal, day.date, rule.due, release, gross - fee))
            if release is None:
                problems.append(dict(**tk, status="UNKNOWN", action="cash_release",
                                     reason="unproved_settlement_or_open"))
    require(spending <= cash_open, "purchase", "insufficient_cash_before_payments", **k)

    cash = cash_open - spending
    for _, item in sorted(payments.items()):
        cash += pay(item, opened, paid, state.model)
    for right in opened.values():
        require(right.planned > day.date, "dividend_payment", "unproved_due_payment", "UNKNOWN",
                security_id=right.security_id, origin=right.origin, **k)

    next_state = State(state.model, day.date, state.mode, cash, tuple(sorted(positions.items())),
                       tuple(opened[key] for key in sorted(opened)), tuple(sorted(queue, key=lambda x: x.key)),
                       tuple(sorted(applied)), tuple(sorted(paid)))
    validate(next_state, calendar)
    return DayResult(next_state, measure(next_state, day.closes), tuple(released), tuple(problems))
