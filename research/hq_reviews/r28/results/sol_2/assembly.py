"""Сборка одного окна из закрепленного счета, исходов, цен и событий"""

from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256

from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r26.results.sol_1.decision import DecisionInput
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import window as r27


EVENT_KEY = ("model", "date", "security_id", "type", "origin")
EVENT_FIELDS = (*EVENT_KEY, "amount_usd")
TERM_FIELDS = (*EVENT_KEY, "planned", "per_share")


@dataclass(frozen=True)
class EventDay:
    model: str
    signal: str
    date: str
    events: tuple[dict, ...]
    event_terms: tuple[dict, ...]
    conditions: tuple[dict, ...]
    complete: bool


@dataclass(frozen=True)
class NextSignal:
    data: r27.SignalData
    forecast_sha256: str


@dataclass(frozen=True)
class Handoff:
    decision: DecisionInput
    inventory: bytes
    inventory_sha256: str
    snapshot_sha256: str
    binding_sha256: str


@dataclass(frozen=True)
class Assembly:
    status: str
    daily: tuple[ledger.Daily, ...] = ()
    checkpoint: dict | None = None
    checkpoint_sha256: str | None = None
    handoff: Handoff | None = None
    issues: tuple[dict, ...] = ()

    @property
    def last_valuation(self):
        return self.daily[-1] if self.daily else None


class BlockedSession(ValueError):
    def __init__(self, date, issues):
        super().__init__("session_inputs_blocked")
        self.date = date
        self.issues = tuple(issues)


def status_of(issues):
    states = {issue["status"] for issue in issues}
    return "STOP" if "STOP" in states else "UNKNOWN" if "UNKNOWN" in states else "PASS"


def issue(window, day, status, action, reason, **key):
    return {**window.key, "date": day, "status": status, "action": action, "reason": reason, **key}


def inventory_bytes(decision, forecast_sha256):
    files = {
        "state.csv": intake.table((decision.state,), intake.STATE),
        "holdings.csv": intake.table(decision.holdings, intake.HELD),
        "marks.csv": intake.table(decision.marks, intake.MARKS),
    }
    hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
    hashes["forecast.json"] = forecast_sha256
    return intake.encode(dict(model=decision.state["model"], signal=decision.state["signal"],
                              complete=True, hashes=hashes))


def make_handoff(window, result, forecast_sha256):
    r27.check_digest(forecast_sha256, window, "next_forecast")
    decision = result.next_decision
    raw = inventory_bytes(decision, forecast_sha256)
    inventory_sha = sha256(raw).hexdigest()
    binding = intake.encode(dict(model=decision.state["model"], signal=decision.state["signal"],
                                 inventory_sha256=inventory_sha, snapshot_sha256=result.checkpoint_sha256))
    return Handoff(decision, raw, inventory_sha, result.checkpoint_sha256, sha256(binding).hexdigest())


def origin_terms(window, data, expected_sha, through):
    """Независимо закрепленные строки начисления в формате event_terms Terra B"""
    r27.check_digest(expected_sha, window, "origin_terms", data)
    anchors = {}
    for row in r27.csv_rows(data, TERM_FIELDS):
        key = row["model"], row["security_id"], row["origin"]
        r27.require(key[0] == window.model and key[1] and row["type"] == ledger.ENTITLEMENT and
                    row["date"] == key[2] and ledger.valid_day(key[2]), window, "dividend",
                    "foreign_origin_term", security_id=key[1], origin=key[2])
        if key[2] > through:
            continue
        planned, rate = row["planned"], ledger.money(row["per_share"])
        r27.require(ledger.valid_day(planned) and planned >= key[2] and rate >= 0 and key not in anchors,
                    window, "dividend", "invalid_or_duplicate_origin_term", security_id=key[1], origin=key[2])
        anchors[key] = planned, rate
    return anchors


def index_events(window, day, rows, action, issues):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            issues.append(issue(window, day, "STOP", action, "invalid_event_row"))
            continue
        key = tuple(row.get(k, "") for k in EVENT_KEY)
        model, date, sid, kind, origin = key
        extra = dict(date=date or day, security_id=sid, type=kind, origin=origin)
        valid = model == window.model and sid and ledger.valid_day(date) and ledger.valid_day(origin)
        if not valid or key in result:
            issues.append(issue(window, day, "STOP", action, "invalid_or_duplicate_event_key", **extra))
            continue
        result[key] = row
    return result


def events_for_day(window, day, previous, supplied, anchors):
    notes, events, overnight = [], [], []
    if not isinstance(supplied, EventDay) or (supplied.model, supplied.signal, supplied.date) != (
        window.model, window.signal, day,
    ):
        return events, overnight, [issue(window, day, "STOP", "events", "foreign_event_day")]
    if supplied.complete is not True:
        notes.append(issue(window, day, "UNKNOWN", "events", "unproved_event_completeness"))
    for row in supplied.conditions:
        if not isinstance(row, dict):
            notes.append(issue(window, day, "STOP", "event_condition", "invalid_event_condition"))
            continue
        sid, origin, kind = (row.get(k, "") for k in ("security_id", "origin", "type"))
        source, action_status = row.get("source_status"), row.get("action_status")
        extra = dict(security_id=sid, origin=origin, type=kind, source_status=source or "")
        if ((row.get("model"), row.get("signal"), row.get("date")) != (window.model, window.signal, day)
                or not sid or not ledger.valid_day(origin)
                or source not in ("STOP", "UNKNOWN", "PASS") or action_status not in ("STOP", "UNKNOWN", "PASS")):
            notes.append(issue(window, day, "STOP", "event_condition", "invalid_event_condition", **extra))
        elif source in ("STOP", "UNKNOWN") or action_status != "PASS":
            blocked = status_of(({"status": source}, {"status": action_status}))
            notes.append(issue(window, day, blocked, row.get("action") or "accrual",
                               row.get("reason") or "unproved_event_condition", **extra))
    amounts = index_events(window, day, supplied.events, "dividend", notes)
    terms = index_events(window, day, supplied.event_terms, "event_terms", notes)
    for model, sid, origin in sorted(anchors):
        if origin == day and (model, day, sid, ledger.ENTITLEMENT, origin) not in amounts:
            notes.append(issue(window, day, "UNKNOWN", "accrual", "missing_anchored_entitlement",
                               security_id=sid, type=ledger.ENTITLEMENT, origin=origin))
    for key in sorted(amounts.keys() | terms.keys()):
        model, when, sid, kind, origin = key
        extra = dict(date=when, security_id=sid, type=kind, origin=origin)
        if kind not in (ledger.ENTITLEMENT, ledger.PAYMENT) or not (
            when == day or previous < when < day and kind == ledger.PAYMENT
        ):
            notes.append(issue(window, day, "STOP", "dividend", "event_outside_session", **extra))
            continue
        anchor = anchors.get((model, sid, origin))
        if key not in amounts or key not in terms or anchor is None:
            notes.append(issue(window, day, "UNKNOWN", "event_terms", "unpaired_or_unproved_event_terms", **extra))
            continue
        try:
            stamp, rate = terms[key]["planned"], ledger.money(terms[key]["per_share"])
            amount = ledger.money(amounts[key]["amount_usd"])
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            notes.append(issue(window, day, "STOP", "event_terms", "invalid_event_amount_or_rate", **extra))
            continue
        if ((stamp, rate) != anchor or (kind == ledger.PAYMENT and stamp != when)
                or (kind == ledger.ENTITLEMENT and origin != when)):
            notes.append(issue(window, day, "STOP", "event_terms", "rate_or_date_differs_from_origin", **extra))
            continue
        item = ledger.Event(*key, amount, stamp, rate)
        (events if when == day else overnight).append(item)
    return events, overnight, notes


def needed_prices(opening, trades):
    """Остатки для определения зависимости запроса из уже данных исходов"""
    before = dict(opening.positions)
    after = before.copy()
    traded = set()
    for row in trades:
        if row.shares:
            traded.add(row.security_id)
            after[row.security_id] = after.get(row.security_id, 0) + row.shares
    positive = {sid for sid, q in after.items() if q > 0}
    return traded, positive


def read_prices(window, day, needed, trading, quote):
    accepted, notes = [], []
    for sid in sorted(needed):
        action = "execution_price" if sid in trading else "valuation"
        try:
            answer = quote(day, sid)
        except (ValueError, KeyError, TypeError, OSError):
            notes.append(issue(window, day, "STOP", action, "quote_refused", security_id=sid))
            continue
        if not isinstance(answer, dict) or tuple(answer.get(k) for k in ("signal", "date", "security_id")) != (
            window.signal, day, sid,
        ):
            notes.append(issue(window, day, "STOP", action, "foreign_quote_key", security_id=sid))
            continue
        state = answer.get("status", "UNKNOWN")
        if state != "OK":
            notes.append(issue(window, day, "UNKNOWN" if state != "STOP" else "STOP", action,
                               answer.get("reason") or "unproved_quote", security_id=sid,
                               source_status=answer.get("source_status") or state))
            continue
        try:
            value = ledger.money(answer["value_usd"])
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            value = None
        if value is None or value <= 0:
            notes.append(issue(window, day, "STOP", action, "invalid_admitted_price", security_id=sid))
        else:
            accepted.append(r27.Close(window.signal, day, sid, value, "PASS"))
    return accepted, notes


class DeferredSession:
    """R27 читает поля сессии, только когда доходит до нее"""

    def __init__(self, date, load):
        self.date = date
        self.load = load

    @cached_property
    def data(self):
        return self.load()

    @property
    def closes(self):
        return self.data.closes

    @property
    def events(self):
        return self.data.events

    @property
    def certified(self):
        return self.data.certified

    @property
    def off_session_payments(self):
        return self.data.off_session_payments


def session_inputs(window, day, previous, needed, trading, quote, event_day, anchors):
    try:
        feed = event_day(day)
    except (ValueError, KeyError, TypeError, OSError):
        feed = None
    events, overnight, faults = events_for_day(window, day, previous, feed, anchors)
    marks, price_faults = read_prices(window, day, needed, trading, quote)
    if faults or price_faults:
        raise BlockedSession(day, [*faults, *price_faults])
    return r27.DatedSession(day, tuple(marks), tuple(events), True, tuple(overnight))


def stopped_prefix(window, calendar, snapshot, files, trust, feed, bad_day, issues):
    good = tuple(day for day in feed if day.date < bad_day and "data" in vars(day)) if bad_day else ()
    daily = ()
    if good:
        try:
            prefix = r27.execute_window(window, calendar, snapshot, files, trust, good, through=good[-1].date)
            daily = prefix.daily
            issues = (*prefix.issues, *issues)
        except ledger.LedgerError as exc:
            issues = (*issues, r27.normalized_error(exc, window))
    return Assembly(status_of(issues), daily=daily, issues=tuple(issues))


def assemble_window(window, calendar, snapshot, files, trust, *, quote, event_day, origin_tape,
                    origin_sha256, through=None, next_signal=None):
    """Вернуть расчет одного окна либо последний допустимый счет и все препятствия дня"""
    stop = window.boundary if through is None else through
    try:
        r27.check_digest(trust.snapshot, window, "snapshot")
        opening = ledger.restore(snapshot, calendar, expected_sha256=trust.snapshot)
        r27.require((opening.model, opening.as_of, opening.mode) == (window.model, window.signal, window.mode),
                    window, "checkpoint", "snapshot_book_date_or_mode")
        trades = r27.bind_trades(window, files, trust, dict(opening.positions))
        anchors = origin_terms(window, origin_tape, origin_sha256, stop)
        r27.require(next_signal is None or (stop == window.boundary and window.boundary_type == "SIGNAL"),
                    window, "next_signal", "next_input_outside_signal")
    except ledger.LedgerError as exc:
        record = r27.normalized_error(exc, window)
        return Assembly(record["status"], issues=(record,))
    except (AttributeError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return Assembly("STOP", issues=(issue(window, window.signal, "STOP", "input_gate", "invalid_window_input"),))

    trading, after = needed_prices(opening, trades)
    dates = [d for d in calendar.sessions if window.signal < d <= stop]
    feed = []
    for previous, day in zip([window.signal, *dates], dates):
        current_trades = trading if day == window.execution else set()
        needed = after | current_trades
        load = lambda day=day, previous=previous, needed=needed, current_trades=current_trades: session_inputs(
            window, day, previous, needed, current_trades, quote, event_day, anchors
        )
        feed.append(DeferredSession(day, load))

    try:
        result = r27.execute_window(window, calendar, snapshot, files, trust, feed, through=stop,
                                    next_signal=next_signal.data if next_signal else None)
    except BlockedSession as exc:
        return stopped_prefix(window, calendar, snapshot, files, trust, feed, exc.date, exc.issues)
    except ledger.LedgerError as exc:
        record = r27.normalized_error(exc, window)
        return stopped_prefix(window, calendar, snapshot, files, trust, feed, record.get("date"), (record,))

    state = status_of(result.issues)
    if state == "STOP":
        return Assembly("STOP", daily=result.daily, issues=result.issues)
    try:
        handoff = make_handoff(window, result, next_signal.forecast_sha256) if result.next_decision else None
    except ledger.LedgerError as exc:
        record = r27.normalized_error(exc, window)
        return Assembly(record["status"], daily=result.daily, issues=(*result.issues, record))
    return Assembly(state, result.daily, result.checkpoint, result.checkpoint_sha256, handoff, result.issues)
