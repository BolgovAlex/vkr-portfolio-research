"""Независимая сверка прав, выплат и кассы на подтвержденном участке R84."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction


MICRO = 1_000_000
CENT_MICRO = 10_000
UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"
YEARS = ("2019", "2021")
SYNTHETIC_IDS = frozenset(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))
EVENT_FIELDS = (
    "year", "signal", "date", "security_id", "trading", "kind", "rows", "status",
    "cash_usd", "ratio", "scheduled",
)


class AuditError(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.issue = {"key": key, "reason": reason}


def _require(condition, key, reason, status="STOP"):
    if not condition:
        raise AuditError(status, key, reason)


def _mapping(value, key):
    _require(isinstance(value, dict), key, "EXPECTED_OBJECT")
    return value


def _field(record, name, key):
    _require(name in record, f"{key}/{name}", "MISSING_FIELD", UNKNOWN)
    return record[name]


def _rows(value, key):
    _require(isinstance(value, list) and all(isinstance(item, dict) for item in value),
             key, "EXPECTED_OBJECT_LIST")
    return value


def _integer(value, key, minimum=None):
    _require(type(value) is int and (minimum is None or value >= minimum),
             key, "INVALID_INTEGER")
    return value


def _date(value, key):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise AuditError("STOP", key, "INVALID_ISO_DATE") from None
    _require(value == parsed.isoformat(), key, "INVALID_ISO_DATE")
    return parsed


def _security(value, key):
    _require(isinstance(value, str) and value in SYNTHETIC_IDS, f"{key}/{value}",
             "INVALID_SYNTHETIC_SECURITY")
    return value


class Calendar:
    def __init__(self, year, rows):
        self.year = year
        self.start = f"{int(year) - 1}-12-31"
        self.end = f"{year}-12-31"
        sessions, signals = [], []
        expected = date.fromisoformat(self.start).toordinal()
        for row in _rows(rows, "calendar"):
            day = _field(row, "date", "calendar")
            row_key = f"calendar/{day}"
            _require(_field(row, "year", row_key) == year, row_key, "WRONG_START")
            parsed = _date(day, row_key)
            _require(parsed.toordinal() == expected and day <= self.end, row_key,
                     "NONCONTIGUOUS_CALENDAR")
            expected += 1
            trading = _field(row, "trading", row_key)
            settlement = _field(row, "settlement", row_key)
            signal = _field(row, "signal", row_key)
            _require(all(flag in ("0", "1") for flag in (trading, settlement, signal)),
                     row_key, "INVALID_CALENDAR_FLAGS")
            if trading == "1":
                sessions.append(day)
            if signal == "1":
                _require(trading == "1", row_key, "SIGNAL_ON_NONTRADING_DATE")
                signals.append(day)
        _require(expected == date.fromisoformat(self.end).toordinal() + 1,
                 "calendar", "INCOMPLETE_YEAR_CALENDAR", UNKNOWN)
        _require(len(sessions) == 253 and len(signals) == 12
                 and sessions[0] == signals[0] == self.start and sessions[-1] == self.end,
                 "calendar", "INVALID_R84_CALENDAR")
        self.sessions = tuple(sessions[1:])
        self.signals = tuple(signals)

    def pay_close(self, planned, origin, key):
        if planned == OUTSIDE:
            return OUTSIDE
        _date(planned, key)
        _require(origin <= planned <= self.end, key, "PLANNED_DATE_OUT_OF_RANGE")
        return self.sessions[bisect_left(self.sessions, planned)]

    @staticmethod
    def strictly_after(dates, pivot):
        i = bisect_right(dates, pivot)
        return dates[i] if i < len(dates) else OUTSIDE

    def signal_for(self, day):
        return self.signals[bisect_left(self.signals, day) - 1]


def _claims(rows, calendar, at, key):
    claims = {}
    for row in _rows(rows, key):
        sid = _security(_field(row, "security_id", key), key)
        origin = _field(row, "origin", key)
        _date(origin, key)
        item_key = f"{key}/{sid}/{origin}"
        _require(calendar.start <= origin <= at, item_key, "INVALID_RIGHT_ORIGIN")
        planned = _field(row, "planned", item_key)
        calendar.pay_close(planned, origin, item_key)
        amount = _integer(_field(row, "amount_micro", item_key), item_key, 0)
        claim_key = (sid, origin)
        _require(claim_key not in claims, item_key, "DUPLICATE_RIGHT")
        claims[claim_key] = {
            "security_id": sid, "origin": origin, "planned": planned, "amount_micro": amount,
        }
    return claims


def _total(claims):
    return sum(row["amount_micro"] for row in claims.values())


@dataclass(frozen=True, slots=True)
class Ledger:
    cash: int
    nav: int
    stock: dict
    rights: dict
    unsettled: int


def _ledger(account, model, opening_or_close, calendar, key):
    account = _mapping(account, key)
    _require(_field(account, "date", key) == opening_or_close, key, "ACCOUNT_DATE_MISMATCH")
    _require(_field(account, "model", key) == model, key, "ACCOUNT_MODEL_MISMATCH")
    stock = _mapping(_field(account, "stock", key), f"{key}/stock")
    marks = _mapping(_field(account, "marks_cents", key), f"{key}/marks_cents")
    _require(stock.keys() == marks.keys(), key, "STOCK_MARKS_MISMATCH")
    marked = 0
    for sid, qty in stock.items():
        _security(sid, key)
        q = _integer(qty, f"{key}/stock/{sid}", 1)
        mark = _integer(marks[sid], f"{key}/marks_cents/{sid}", 1)
        marked += q * mark * CENT_MICRO
    rights = _claims(_field(account, "rights", key), calendar, opening_or_close, f"{key}/rights")
    unsettled = 0
    for row in _rows(_field(account, "unsettled", key), f"{key}/unsettled"):
        sid = _security(_field(row, "security_id", key), key)
        unsettled += _integer(_field(row, "amount_micro", key), f"{key}/unsettled/{sid}", 0)
    cash = _integer(_field(account, "cash_micro", key), f"{key}/cash_micro", 0)
    nav = _integer(_field(account, "nav_micro", key), f"{key}/nav_micro", 1)
    _require(nav == cash + marked + _total(rights) + unsettled, key, "NAV_COMPONENTS_MISMATCH")
    return Ledger(cash, nav, stock, rights, unsettled)


def _fill_cash(close, before, key):
    close = _mapping(close, key)
    _require(_field(close, "status", key) == "OK", key, "UNCONFIRMED_CLOSE")
    stock_after = dict(before)
    seen = set()
    trade_cash = fees = 0
    for fill in _rows(_field(close, "fills", key), f"{key}/fills"):
        sid = _security(_field(fill, "security_id", key), key)
        item_key = f"{key}/fills/{sid}"
        _require(sid not in seen, item_key, "DUPLICATE_FILL")
        seen.add(sid)
        change = _integer(_field(fill, "change", item_key), item_key)
        filled = _integer(_field(fill, "filled", item_key), item_key)
        fee = _integer(_field(fill, "fee_micro", item_key), item_key, 0)
        _require(filled in (0, change), item_key, "INVALID_FILL_QUANTITY")
        if filled:
            price = _integer(_field(fill, "price_cents", item_key), item_key, 1)
            _require(fee == 3 * abs(filled) * price, item_key, "FEE_MISMATCH")
            trade_cash -= filled * price * CENT_MICRO
            qty = stock_after.get(sid, 0) + filled
            _require(qty >= 0, item_key, "NEGATIVE_HOLDING")
            if qty:
                stock_after[sid] = qty
            else:
                stock_after.pop(sid, None)
        else:
            _require(fee == 0, item_key, "UNFILLED_ORDER_WITH_FEE")
        fees += fee
    return stock_after, trade_cash, fees


def _event_terms(event, calendar, key):
    if (event["kind"] != "dividends" or event["ratio"] or event["rows"] != "1"
            or event["status"] not in ("CONDITIONAL", UNKNOWN)):
        return "UNSUPPORTED_TERMS", UNKNOWN, UNKNOWN
    planned = event["scheduled"]
    pay_close = UNKNOWN if planned in ("", UNKNOWN) else calendar.pay_close(planned, event["date"], key)
    if event["cash_usd"] in ("", UNKNOWN):
        return "UNKNOWN_RATE", UNKNOWN, pay_close
    try:
        usd = Decimal(event["cash_usd"])
    except InvalidOperation:
        raise AuditError("STOP", key, "INVALID_DIVIDEND_RATE") from None
    _require(usd.is_finite() and usd >= 0, key, "INVALID_DIVIDEND_RATE")
    micro = Fraction(usd) * MICRO
    _require(micro.denominator == 1, key, "SUB_MICRO_DIVIDEND_RATE")
    if pay_close == UNKNOWN:
        return "UNKNOWN_PLANNED_DATE", micro.numerator, UNKNOWN
    if event["status"] == UNKNOWN:
        return "UNKNOWN_TERMS", micro.numerator, pay_close
    return "KNOWN", micro.numerator, pay_close


def _earn(observation, before, after, calendar, day, signal):
    key = f"{calendar.year}/{day}/observation"
    observation = _mapping(observation, key)
    _require(_field(observation, "signal", key) == signal, key, "OBSERVATION_SIGNAL_MISMATCH")
    ids = _field(observation, "ids", key)
    _require(isinstance(ids, list), key, "EXPECTED_SECURITY_LIST")
    covered = {_security(sid, key) for sid in ids}
    _require(len(covered) == len(ids), key, "DUPLICATE_SECURITY")
    missing = sorted(before.keys() - covered)
    _require(not missing, f"{key}/{','.join(missing)}", "HELD_ISSUE_OUTSIDE_COVERAGE", UNKNOWN)
    earned, witness, seen = {}, [], set()
    for event in _rows(_field(observation, "events", key), f"{key}/events"):
        sid = _security(_field(event, "security_id", key), key)
        event_key = f"{key}/{sid}"
        _require(all(isinstance(_field(event, field, event_key), str) for field in EVENT_FIELDS),
                 event_key, "EVENT_FIELDS_MUST_BE_STRINGS")
        _require((event["year"], event["date"], event["signal"], event["trading"]) ==
                 (calendar.year, day, signal, "1"), event_key, "EVENT_OUTSIDE_SESSION")
        _require(sid in covered, event_key, "EVENT_OUTSIDE_COVERAGE")
        count = event["rows"]
        _require(count.isascii() and count.isdecimal() and not count.startswith("0"),
                 event_key, "INVALID_EVENT_ROW_COUNT")
        pair = (sid, event["kind"])
        _require(pair not in seen, event_key, "DUPLICATE_EVENT")
        seen.add(pair)
        qty_in, qty_out = before.get(sid, 0), after.get(sid, 0)
        terms, rate, close = _event_terms(event, calendar, event_key)
        if terms != "KNOWN":
            if qty_in:
                status = "STOP" if terms == "UNSUPPORTED_TERMS" else UNKNOWN
                raise AuditError(status, event_key, terms)
            actual, wrong = 0, UNKNOWN if qty_out else 0
            kind = UNKNOWN if qty_out else "UNCHANGED"
        else:
            actual, wrong = qty_in * rate, qty_out * rate
            if qty_in:
                earned[(sid, day)] = {
                    "security_id": sid, "origin": day, "planned": event["scheduled"],
                    "amount_micro": actual,
                }
            if qty_in == qty_out:
                kind = "UNCHANGED"
            elif not qty_out:
                kind = "LOST_KEY"
            elif not qty_in:
                kind = "ADDED_KEY"
            else:
                kind = "CHANGED_QUANTITY"
        witness.append({
            "year": calendar.year, "date": day, "signal": signal, "security_id": sid,
            "kind": event["kind"], "source_status": event["status"], "terms": terms,
            "incoming_position": "HELD" if qty_in else "NO_POSITION",
            "quantity_before": qty_in, "quantity_after": qty_out,
            "rate_micro_per_share": rate, "planned": event["scheduled"] or UNKNOWN,
            "planned_pay_close": close, "earned_micro": actual, "post_basis_earned_micro": wrong,
            "post_basis_effect": kind,
            "post_basis_minus_base_micro": UNKNOWN if wrong == UNKNOWN else wrong - actual,
        })
    return earned, witness


def _move_rights(previous, earned, calendar, day, key):
    _require(previous.keys().isdisjoint(earned), key, "DUPLICATE_OPEN_RIGHT")
    paid, still_open = {}, {}
    for claim_key, row in (previous | earned).items():
        close = calendar.pay_close(row["planned"], row["origin"], key)
        _require(close == OUTSIDE or close >= day, key, "OVERDUE_RIGHT_ON_ENTRY")
        (paid if close == day else still_open)[claim_key] = row
    return paid, still_open


def _audit_day(entry, previous, calendar, model, day):
    key = f"{calendar.year}/{day}"
    entry = _mapping(entry, key)
    _require(_field(entry, "date", key) == day, key, "GAP_OR_WRONG_DAY")
    signal = calendar.signal_for(day)
    _require(_field(entry, "signal", key) == signal, key, "WINDOW_SIGNAL_MISMATCH")
    result = _mapping(_field(entry, "day", key), f"{key}/day")
    _require(_field(result, "status", key) == "OK", key, "UNCONFIRMED_DAY")
    account = _mapping(_field(result, "account", key), f"{key}/day/account")
    after = _ledger(account, model, day, calendar, f"{key}/day/account")
    stock, net_trade_cash, fees = _fill_cash(_field(entry, "close", key), previous.stock, key)
    _require(after.stock == stock, key, "CLOSING_STOCK_DIFFERS_FROM_FILLS")
    if "fees_micro" in result:
        _require(_integer(result["fees_micro"], f"{key}/fees_micro", 0) == fees,
                 key, "DAY_FEES_DIFFER_FROM_FILLS")

    earned, event_rows = _earn(_field(entry, "observation", key), previous.stock, stock,
                               calendar, day, signal)
    paid, open_rights = _move_rights(previous.rights, earned, calendar, day, key)
    actions = _mapping(_field(entry, "actions", key), f"{key}/actions")
    _require(_field(actions, "status", key) == "OK", key, "UNCONFIRMED_RIGHTS")
    for field, claims in (("earned", earned), ("paid", paid), ("rights", open_rights)):
        reported = _claims(_field(actions, field, key), calendar, day, f"{key}/actions/{field}")
        _require(reported == claims, f"{key}/actions/{field}", "RIGHTS_KEYS_OR_TERMS_MISMATCH")
    earned_micro, paid_micro = _total(earned), _total(paid)
    for field, amount in (("earned_micro", earned_micro), ("paid_micro", paid_micro)):
        stated = _integer(_field(actions, field, key), f"{key}/actions/{field}", 0)
        _require(stated == amount, f"{key}/actions/{field}", "RIGHTS_AMOUNT_MISMATCH")
    _require(after.rights == open_rights, key, "ACCOUNT_RIGHTS_MISMATCH")
    if "paid_at_close" in account:
        reported_paid = _claims(account["paid_at_close"], calendar, day, f"{key}/paid_at_close")
        _require(reported_paid == paid, key, "ACCOUNT_PAID_AT_CLOSE_MISMATCH")

    cash_other = net_trade_cash - fees - (after.unsettled - previous.unsettled)
    cash_before_payment = previous.cash + cash_other
    _require(cash_before_payment >= 0, key, "CASH_PREMATURELY_FUNDED_BY_PAYMENT")
    _require(after.cash == cash_before_payment + paid_micro, key, "CASH_PAYMENT_MISMATCH")
    signal_cash = OUTSIDE
    if day in calendar.signals:
        signal_cash = cash_before_payment
        if "decision_account" in result:
            decision_account = _mapping(result["decision_account"], f"{key}/decision_account")
            stated_cash = _integer(_field(decision_account, "cash_micro", key), key, 0)
            stated_nav = _integer(_field(decision_account, "nav_micro", key), key, 1)
            _require(stated_cash == signal_cash and stated_nav == after.nav, key,
                     "DECISION_CASH_OR_NAV_MISMATCH")
    decision = _field(entry, "decision", key)
    first_session = calendar.strictly_after(calendar.sessions, signal)
    _require((decision is not None) == (day == first_session), key, "DECISION_ON_WRONG_SESSION")
    if decision is not None:
        decision = _mapping(decision, f"{key}/decision")
        _require(_field(decision, "status", key) == "OK", key, "UNCONFIRMED_DECISION")

    row_deltas = [row["post_basis_minus_base_micro"] for row in event_rows]
    daily_basis = UNKNOWN if UNKNOWN in row_deltas else sum(row_deltas)
    daily = {
        "date": day, "signal": signal, "opening_claims_micro": _total(previous.rights),
        "earned_count": len(earned), "earned_micro": earned_micro, "paid_count": len(paid),
        "paid_micro": paid_micro, "open_claims_micro": _total(open_rights),
        "closing_cash_micro": after.cash, "cash_before_payment_micro": cash_before_payment,
        "cash_change_other_micro": cash_other, "cash_from_rights_micro": paid_micro,
        "decision_cash_micro": signal_cash, "closing_nav_micro": after.nav,
        "rights_nav_change_micro": earned_micro,
        "post_basis_nav_error_micro": daily_basis,
        "double_income_nav_error_micro": paid_micro, "double_income_cash_error_micro": 0,
    }
    return after, earned, paid, event_rows, daily, decision is not None


def _claim_rows(history, paid_dates, scheduled_decisions, boundary, calendar):
    rows = []
    for key in sorted(history, key=lambda key: (key[1], key[0])):
        claim, source = history[key]
        due = calendar.pay_close(claim["planned"], claim["origin"], "right")
        signal = Calendar.strictly_after(calendar.signals, due)
        paid = paid_dates.get(key)
        next_open = Calendar.strictly_after(calendar.sessions, paid) if paid else (
            OUTSIDE if due == OUTSIDE else UNKNOWN
        )
        decision_cash = OUTSIDE if signal == OUTSIDE else (
            signal if paid and signal <= boundary else UNKNOWN
        )
        if decision_cash == OUTSIDE:
            logged = OUTSIDE
        elif decision_cash == UNKNOWN:
            logged = UNKNOWN
        else:
            logged = signal in scheduled_decisions
        rows.append({
            **claim, "source": source, "planned_pay_close": due,
            "pay_close": paid or (OUTSIDE if due == OUTSIDE else UNKNOWN),
            "available_open": next_open, "first_eligible_signal": signal,
            "first_decision_cash_date": decision_cash,
            "eligible_decision_logged": logged,
            "end_state": "PAID" if paid is not None else "OPEN",
        })
    return rows


def _basis(events, boundary, initial_nav):
    unknown = [row for row in events if row["post_basis_effect"] == UNKNOWN]
    known = [row for row in events if row["post_basis_effect"] != UNKNOWN]
    deltas = [row["post_basis_minus_base_micro"] for row in known]
    net = sum(deltas)
    cash = sum(row["post_basis_minus_base_micro"] for row in known
               if row["planned_pay_close"] not in (OUTSIDE, UNKNOWN)
               and row["planned_pay_close"] <= boundary)
    cash_unknown = any(row["planned_pay_close"] != OUTSIDE and
                       (row["planned_pay_close"] == UNKNOWN or row["planned_pay_close"] <= boundary)
                       for row in unknown)
    added = sum(row["post_basis_effect"] == "ADDED_KEY" for row in known)
    return {
        "status": UNKNOWN if unknown else "OK",
        "issues": [{"key": f"{row['date']}/{row['security_id']}", "reason": row["terms"]}
                   for row in unknown],
        "lost_right_keys": sum(row["post_basis_effect"] == "LOST_KEY" for row in known),
        "added_right_keys": UNKNOWN if unknown else added,
        "changed_retained_keys": sum(row["post_basis_effect"] == "CHANGED_QUANTITY" for row in known),
        "lost_value_micro": -sum(min(delta, 0) for delta in deltas),
        "added_value_micro": UNKNOWN if unknown else sum(max(delta, 0) for delta in deltas),
        "net_nav_error_micro": UNKNOWN if unknown else net,
        "net_nav_error_bp": UNKNOWN if unknown else _bp(net, initial_nav),
        "closing_cash_error_micro": UNKNOWN if cash_unknown else cash,
        "closing_cash_error_bp": UNKNOWN if cash_unknown else _bp(cash, initial_nav),
    }


def _bp(amount, initial_nav):
    return str(Fraction(amount * 10_000, initial_nav))


def summarize(path):
    """Проверить один сохраненный учебный путь и вернуть расчет по подтвержденным дням."""
    try:
        path = _mapping(path, "path")
        year, model = _field(path, "year", "path"), _field(path, "model", "path")
        _require(year in YEARS and model in ("H", "B", "M"), "path", "INVALID_START_OR_MODEL")
        status = _field(path, "status", "path")
        _require(status in ("OK", "STOP", UNKNOWN), "path/status", "INVALID_PATH_STATUS")
        issues = _rows(_field(path, "issues", "path"), "path/issues")
        _require((status == "OK") == (not issues), "path/issues", "ISSUES_STATUS_MISMATCH")
        issues = [
            {"key": _field(issue, "key", "path/issues"), "reason": _field(issue, "reason", "path/issues")}
            for issue in issues
        ]
        _require(all(isinstance(v, str) and v for item in issues for v in item.values()),
                 "path/issues", "INVALID_ISSUE")
        stop = {name: _field(path, name, "path") for name in ("stop_date", "stop_op")} if issues else {}
        prefix = path.get("prefix", False)
        _require(type(prefix) is bool, "path/prefix", "INVALID_PREFIX_FLAG")
        calendar = Calendar(year, _field(path, "calendar", "path"))
        initial = _ledger(_field(path, "initial", "path"), model, calendar.start, calendar, "initial")
        days = _field(path, "days", "path")
        _require(isinstance(days, list), "path/days", "EXPECTED_DAY_LIST")
    except AuditError as error:
        return {"status": error.status, "issues": [error.issue]}

    history = {key: (claim, "INITIAL") for key, claim in initial.rights.items()}
    paid_dates, recorded_signals = {}, set()
    previous, daily, events = initial, [], []
    for index, entry in enumerate(days):
        if index >= len(calendar.sessions):
            status, issues = "STOP", [{"key": "path/days", "reason": "DAYS_AFTER_YEAR_END"}]
            stop = {"stop_date": calendar.end, "stop_op": "rights_analysis"}
            break
        day = calendar.sessions[index]
        try:
            after, earned, paid, details, record, decision_logged = _audit_day(
                entry, previous, calendar, model, day
            )
        except AuditError as error:
            status, issues = error.status, [error.issue]
            stop = {"stop_date": day, "stop_op": "rights_analysis"}
            break
        history.update({key: (claim, "EARNED") for key, claim in earned.items()})
        paid_dates.update(dict.fromkeys(paid, day))
        if decision_logged:
            recorded_signals.add(record["signal"])
        daily.append(record)
        events.extend(details)
        previous = after

    boundary = daily[-1]["date"] if daily else calendar.start
    completed = status == "OK" and len(daily) == len(calendar.sessions)
    if status == "OK" and not completed and not prefix:
        next_day = calendar.sessions[len(daily)]
        status, issues = UNKNOWN, [{"key": next_day, "reason": "INCOMPLETE_UNDECLARED_PREFIX"}]
        stop = {"stop_date": next_day, "stop_op": "rights_analysis"}

    earned_micro = sum(row["earned_micro"] for row in daily)
    paid_micro = sum(row["paid_micro"] for row in daily)
    return {
        "status": status, "issues": issues, **stop,
        "year": year, "model": model, "initial_date": calendar.start,
        "initial_nav_micro": initial.nav, "last_confirmed_date": boundary,
        "confirmed_days": len(daily), "completed_year": completed,
        "initial_open_count": len(initial.rights), "initial_open_micro": _total(initial.rights),
        "earned_count": sum(row["earned_count"] for row in daily), "earned_micro": earned_micro,
        "earned_nav_bp": _bp(earned_micro, initial.nav),
        "paid_count": len(paid_dates), "paid_micro": paid_micro,
        "paid_cash_bp": _bp(paid_micro, initial.nav),
        "open_count_at_boundary": len(previous.rights), "open_micro_at_boundary": _total(previous.rights),
        "year_end_open_micro": _total(previous.rights) if completed else UNKNOWN,
        "basis_error": _basis(events, boundary, initial.nav),
        "double_income_error": {"nav_micro": paid_micro, "nav_bp": _bp(paid_micro, initial.nav),
                                "cash_micro": 0, "cash_bp": "0"},
        "claims": _claim_rows(history, paid_dates, recorded_signals, boundary, calendar),
        "events": events, "days": daily,
        "actual_payment_date": UNKNOWN, "actual_payment_amount_micro": UNKNOWN,
        "actual_spendability": UNKNOWN,
    }
