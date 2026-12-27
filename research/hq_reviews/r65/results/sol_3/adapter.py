"""Разложение начисленных прав и диагностика двух правил признания"""

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
HQ = "research/hq_reviews"
REG = f"{HQ}/r58/results/sol_3/output/register.csv"
WINDOWS = f"{HQ}/r25/inputs/windows.csv"
START, END = "2019-12-31", "2020-04-30"
MODELS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
UNKNOWN = "UNKNOWN"
MICRO = 1_000_000
COMPONENTS = ("initial_micro", "target_micro", "cash_cut_micro", "rejection_micro", "fee_effect_micro", "net_micro")


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.row = dict(status=status, key=key, reason=reason)


def need(test, key, reason, status="STOP"):
    if not test:
        raise Issue(status, key, reason)


def iso(value, key):
    try:
        valid = date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        valid = False
    need(valid, key, "INVALID_DATE")
    return value


def integer(value, key, low=None):
    need(value not in (None, "", UNKNOWN), key, "MISSING_VALUE", UNKNOWN)
    try:
        result = int(value)
    except (TypeError, ValueError) as err:
        raise Issue("STOP", key, "EXPECTED_INTEGER") from err
    need(low is None or result >= low, key, "WRONG_SIGN")
    return result


def rows(path, fields, accept=None):
    need(path.is_file(), path.name, "MISSING_INPUT_FILE", UNKNOWN)
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        header = reader.fieldnames or []
        need(set(fields.split()) <= set(header) and len(header) == len(set(header)), path.name, "SCHEMA_MISMATCH")
        result = []
        for record in reader:
            if accept is not None and not accept(record):
                continue
            need(None not in record and None not in record.values(), f"{path.name}/{reader.line_num}", "ROW_WIDTH")
            result.append(record)
        return result


def keyed(data, fields, context):
    result = {}
    for row in data:
        key = tuple(row[name] for name in fields.split())
        need(all(key) and key not in result, f"{context}/{'/'.join(key)}", "EMPTY_OR_DUPLICATE_KEY")
        result[key] = row
    return result


def groups(data, key):
    result = defaultdict(list)
    for row in data:
        result[key(row)].append(row)
    return result


def sum_money(values):
    seq = list(values)
    return UNKNOWN if UNKNOWN in seq else sum(seq)


def subtract(left, right):
    return UNKNOWN if UNKNOWN in (left, right) else left - right


def value(quantity, rate):
    if quantity == 0:
        return 0
    return UNKNOWN if rate == UNKNOWN else quantity * rate


def decompose(held, goal, order, fill, rate, at_execution):
    """Событие ex на сессии исполнения использует количество до сделки"""
    target = goal - held
    next_day = rate if not at_execution else 0
    entitled = held if at_execution else held + fill
    return dict(initial_micro=value(held, rate), target_micro=value(target, next_day),
                cash_cut_micro=value(order - target, next_day), rejection_micro=value(fill - order, next_day),
                fee_effect_micro=0, net_micro=value(entitled, rate),
                initial_plus_target_micro=value(held if at_execution else goal, rate),
                after_fill_micro=value(held + fill, rate),
                after_fill_error_micro=value(fill, rate) if at_execution else 0)


def windows():
    data = rows(ROOT / WINDOWS, "signal execution end sessions", lambda r: START <= r["signal"] < END)
    need(bool(data) and data[0]["signal"] == START and data[-1]["end"] == END, "windows", "R65_BOUNDARY")
    for row in data:
        signal, execute, end = (iso(row[k], f"windows/{k}") for k in ("signal", "execution", "end"))
        need(signal < execute <= end, signal, "WINDOW_DATE_ORDER")
    need(all(a["end"] == b["signal"] for a, b in zip(data, data[1:])), "windows", "NONCONTIGUOUS_WINDOWS")
    return {r["signal"]: r for r in data}


def book_states(fixed, calendar):
    daily = keyed(rows(fixed / "daily.csv", "model date cash rights pending equity nav earned"), "model date", "daily")
    by_model = {m: sorted(d for b, d in daily if b == m) for m in MODELS}
    dates = by_model[MODELS[0]]
    need(bool(dates) and dates[0] == START and dates[-1] == END, "daily", "MISSING_BOUNDARY_DATE", UNKNOWN)
    for day in dates:
        iso(day, f"daily/{day}")
    need(set(daily) == {(m, d) for m in MODELS for d in dates}, "daily", "INCOMPLETE_COMMON_DATES", UNKNOWN)
    date_window = {}
    for signal, window in calendar.items():
        days = [d for d in dates if signal < d <= window["end"]]
        need(len(days) == int(window["sessions"]) and days[0] == window["execution"] and days[-1] == window["end"],
             f"daily/{signal}", "MISSING_WINDOW_SESSION", UNKNOWN)
        date_window.update(dict.fromkeys(days, signal))
    quantities, equity = defaultdict(dict), defaultdict(int)
    pos = keyed(rows(fixed / "positions.csv", "model date security_id shares cents"), "model date security_id", "positions")
    for (m, d, sid), row in pos.items():
        key = f"{m}/{d}/{sid}"
        need((m, d) in daily, key, "POSITION_OUTSIDE_COMMON_DATES")
        q = integer(row["shares"], key, 1)
        quantities[m, d][sid] = q
        equity[m, d] += q * integer(row["cents"], key, 1) * 10_000
    accounts = {}
    for key, row in daily.items():
        ident = "/".join(key)
        accounts[key] = a = {name: integer(row[name], f"{ident}/{name}", 0)
                             for name in ("cash", "rights", "pending", "equity", "nav", "earned")}
        need(a["equity"] == equity[key], ident, "STOCK_AND_EQUITY_MISMATCH", UNKNOWN if equity[key] < a["equity"] else "STOP")
        need(a["nav"] == sum(a[x] for x in ("cash", "rights", "pending", "equity")), ident, "NAV_COMPONENTS_MISMATCH")
    return accounts, quantities, date_window, dict(zip(dates[1:], dates))


def quantities_at_signal(folder, fixed, calendar, accounts, positions):
    before = keyed(rows(folder / "before.csv", "model signal security_id nav_micro cash_micro held goal order limit_cents"),
                   "model signal security_id", "before")
    filled = keyed(rows(fixed / "orders.csv", "model signal date security_id order limit_cents fill"),
                   "model signal security_id", "orders")
    book_windows = {(m, s) for m in MODELS for s in calendar}
    need({key[:2] for key in before} == book_windows, "before", "INCOMPLETE_BOOK_SIGNALS", UNKNOWN)
    sent = {key for key, row in before.items() if integer(row["order"], "/".join(key)) != 0}
    missing, extra = sorted(sent - filled.keys()), sorted(filled.keys() - sent)
    if missing:
        raise Issue(UNKNOWN, "/".join(missing[0]), "SUBMITTED_ORDER_MISSING")
    if extra:
        raise Issue("STOP", "/".join(extra[0]), "FILL_OR_ORDER_WITHOUT_SUBMISSION")
    basis = {}
    for m, signal in sorted(book_windows):
        for sid in positions[m, signal]:
            need((m, signal, sid) in before, f"{m}/{signal}/{sid}", "HELD_ISSUE_MISSING_FROM_DECISIONS", UNKNOWN)
    for (m, signal, sid), row in before.items():
        key = f"{m}/{signal}/{sid}"
        state = accounts[m, signal]
        a, b = (integer(row[name], f"{key}/{name}", 0) for name in ("nav_micro", "cash_micro"))
        need((a, b) == (state["nav"], state["cash"]), key, "SIGNAL_ACCOUNT_MISMATCH")
        q, g, o = (integer(row[name], f"{key}/{name}", None if name == "order" else 0) for name in ("held", "goal", "order"))
        need(q == positions[m, signal].get(sid, 0), key, "PRE_SIGNAL_QUANTITY_MISMATCH")
        f = 0
        if o:
            actual = filled[m, signal, sid]
            need(actual["date"] == calendar[signal]["execution"] and integer(actual["order"], key) == o
                 and actual["limit_cents"] == row["limit_cents"], key, "ORDER_KEYS_OR_TERMS_CONFLICT")
            f = integer(actual["fill"], key)
        need(abs(f) <= abs(o) and f * o >= 0 and min(q + o, q + f) >= 0, key, "INVALID_ORDER_OR_FILL_QUANTITY")
        basis[m, signal, sid] = (q, g, o, f)
    for model, signal in sorted(book_windows):
        execution = calendar[signal]["execution"]
        for sid in positions[model, execution]:
            need((model, signal, sid) in basis, f"{model}/{execution}/{sid}", "POST_TRADE_STOCK_OUTSIDE_DECISIONS")
    return basis


def terms_at_origin(folder, calendar, date_window, basis, issues):
    fields = ("signal date security_id symbol terms_status issue_reason source_event_type source_status "
              "source_usability source_cash_decimal source_planned_date per_share_micro planned_date first_model_close")
    register = keyed(rows(ROOT / REG, fields, lambda r: START < r["date"] <= END),
                     "signal date security_id", "register")
    local = keyed(rows(folder / "events.csv", "signal date security_id event_type source_status cash_per_share_usd scheduled_date usability"),
                  "signal date security_id", "analysis/events")
    decision_keys = {(s, sid) for _, s, sid in basis}
    expected = {key for key in register if (key[0], key[2]) in decision_keys}
    missing, extra = sorted(expected - local.keys()), sorted(local.keys() - expected)
    issues.extend(Issue(UNKNOWN, "/".join(key), "MISSING_SCOPED_EVENT").row for key in missing)
    if extra:
        raise Issue("STOP", "/".join(extra[0]), "SCOPED_EVENT_OUTSIDE_REGISTER_OR_DECISIONS")
    for (signal, origin, sid), row in register.items():
        key = f"{origin}/{sid}"
        need(signal in calendar and date_window.get(origin) == signal, key, "EVENT_OUTSIDE_SIGNAL_WINDOW")
        if (signal, origin, sid) in local:
            origin_row = local[signal, origin, sid]
            need(all(origin_row[l] == row[r] for l, r in (
                ("event_type", "source_event_type"), ("source_status", "source_status"), ("usability", "source_usability"),
                ("cash_per_share_usd", "source_cash_decimal"), ("scheduled_date", "source_planned_date"))),
                key, "SCOPED_EVENT_TERMS_MISMATCH")
        row["rate"] = UNKNOWN
        if row["terms_status"] == "OK":
            rate = integer(row["per_share_micro"], key, 0)
            try:
                raw = Fraction(Decimal(row["source_cash_decimal"])) * MICRO
            except (InvalidOperation, ValueError, OverflowError) as err:
                raise Issue("STOP", key, "INVALID_SOURCE_AMOUNT") from err
            need(raw == rate and row["source_event_type"] == "dividends", key, "REGISTER_RATE_MISMATCH")
            row["rate"] = rate
    return sorted(register.values(), key=lambda row: (row["date"], row["security_id"])), len(local)


def saved_events(fixed, dates, terms):
    items = keyed(rows(fixed / "events.csv", "model date security_id origin action amount_micro"),
                  "model origin security_id action", "account_events")
    valid_origins = {(r["date"], r["security_id"]) for r in terms}
    for (model, origin, sid, action), r in items.items():
        key = f"{model}/{origin}/{sid}/{action}"
        day = r["date"]
        need(model in MODELS and day in dates and (origin, sid) in valid_origins and origin <= day,
             key, "EVENT_OUTSIDE_PROVEN_REGISTER")
        need(action in ("EARN", "PAY_AFTER_TRADE", "NO_HOLDING_UNKNOWN_TERMS"), key, "UNSUPPORTED_LEDGER_ACTION")
        need(action == "PAY_AFTER_TRADE" or day == origin, key, "EARN_OUTSIDE_ORIGIN")
    return items


def verify_claim(model, term, amount, journal, issues):
    origin, sid = term["date"], term["security_id"]
    key = f"{model}/{origin}/{sid}"
    record = journal.get((model, origin, sid, "EARN"))
    diagnosis = journal.get((model, origin, sid, "NO_HOLDING_UNKNOWN_TERMS"))
    pay = journal.get((model, origin, sid, "PAY_AFTER_TRADE"))
    rate = term["rate"]
    condition, paid_micro, pay_date = "NO_HOLDING_UNKNOWN_TERMS", 0, UNKNOWN
    due = term["first_model_close"] if rate != UNKNOWN else UNKNOWN
    if rate == UNKNOWN:
        if amount == UNKNOWN:
            issues.append(Issue(UNKNOWN, key, "UNSUPPORTED_TERMS_WITH_PRETRADE_HOLDING").row)
            return "DEPENDENT_RIGHT_UNKNOWN", UNKNOWN, UNKNOWN, UNKNOWN
        need(not record and not pay, key, "ENTRY_WITH_UNSUPPORTED_TERMS")
        if diagnosis is None:
            issues.append(Issue(UNKNOWN, key, "MISSING_NO_HOLDING_DIAGNOSTIC").row)
        else:
            need(diagnosis["amount_micro"] == UNKNOWN, key, "UNKNOWN_RATE_MARKER_CONFLICT")
        return condition, paid_micro, pay_date, due
    need(diagnosis is None, key, "KNOWN_RATE_DIAGNOSTIC_CONFLICT")
    if record is None:
        issues.append(Issue(UNKNOWN, key, "MISSING_EARN_RECORD").row)
    else:
        need(integer(record["amount_micro"], key, 0) == amount, key, "EARN_AMOUNT_MISMATCH")
    if pay is not None:
        pay_date = pay["date"]
        paid_micro = integer(pay["amount_micro"], f"{key}/PAY", 0)
        need(pay_date == due and paid_micro == amount, key, "SAVED_PAYMENT_CONFLICT")
        condition = "CARRIED_PAID" if pay_date[:7] != origin[:7] else "PAID_IN_ORIGIN_MONTH"
    elif due and START < due <= END:
        issues.append(Issue(UNKNOWN, key, "DUE_PAYMENT_MISSING_FROM_LEDGER").row)
        condition, paid_micro = "PAYMENT_RECORD_MISSING", UNKNOWN if amount else 0
    else:
        condition = "OPEN_AT_CUTOFF"
    return condition, paid_micro, pay_date, due


def attribution(calendar, terms, bases, prior, positions, journal, issues):
    for term in terms:
        signal, origin, sid, rate = (term[name] for name in ("signal", "date", "security_id", "rate"))
        first = origin == calendar[signal]["execution"]
        for m in MODELS:
            key = f"{m}/{origin}/{sid}"
            q, g, o, f = bases.get((m, signal, sid), (0, 0, 0, 0))
            before = q if first else q + f
            need((before, q + f) == (positions[m, prior[origin]].get(sid, 0), positions[m, origin].get(sid, 0)),
                 key, "PRETRADE_OR_CLOSING_POSITION_CONFLICT")
            breakdown = decompose(q, g, o, f, rate, first)
            total = sum_money(breakdown[field] for field in COMPONENTS[:-1])
            need(total == UNKNOWN or total == breakdown["net_micro"], key, "DIVIDEND_IDENTITY_MISMATCH")
            merged = sum_money(breakdown[field] for field in ("initial_plus_target_micro", "cash_cut_micro", "rejection_micro"))
            need(merged == UNKNOWN or merged == breakdown["net_micro"], key, "MERGED_DIVIDEND_IDENTITY_MISMATCH")
            condition, paid, day, due = verify_claim(m, term, breakdown["net_micro"], journal, issues)
            yield dict(model=m, signal=signal, origin=origin, security_id=sid, symbol=term["symbol"], on_execution=first,
                       signal_shares=q, goal_shares=g, submitted_change=o, filled_change=f, pretrade_shares=before,
                       after_trade_shares=q + f, per_share_micro=rate, terms_status=term["terms_status"], issue=term["issue_reason"],
                       **breakdown, payment_view=condition, paid_micro=paid, pay_date=day,
                       plan=term["planned_date"] if rate != UNKNOWN else UNKNOWN, expected_model_close=due,
                       actual_payment="UNKNOWN", actual_spendability="UNKNOWN")


def reconcile_days(accounts, prior_day, event_rows, journal, issues):
    derivation = groups(event_rows, lambda r: (r["model"], r["origin"]))
    pays = groups((r for r in journal.values() if r["action"] == "PAY_AFTER_TRADE"), lambda r: (r["model"], r["date"]))
    missing_pay = {(r["model"], r["expected_model_close"]) for r in event_rows if r["payment_view"] == "PAYMENT_RECORD_MISSING"}
    checks = []
    for (model, day), current in sorted(accounts.items()):
        past = accounts[model, prior_day[day]]["rights"] if day in prior_day else 0
        key = f"{model}/{day}"
        expected = sum_money(r["net_micro"] for r in derivation[model, day])
        paid = sum(integer(r["amount_micro"], f"{key}/PAY", 0) for r in pays[model, day])
        state = "OK"
        if expected != UNKNOWN and expected != current["earned"]:
            issues.append(Issue("STOP", key, "DAILY_EARN_MISMATCH").row)
            state = "STOP"
        if (model, day) in missing_pay or expected == UNKNOWN:
            if state == "OK":
                state = UNKNOWN
        elif past + current["earned"] - paid != current["rights"]:
            issues.append(Issue("STOP", key, "DAILY_RIGHTS_ROLL_FORWARD_MISMATCH").row)
            state = "STOP"
        checks.append(dict(model=model, date=day, opening_rights_micro=past, inferred_earned_micro=expected,
                           saved_earned_micro=current["earned"], saved_paid_micro=paid,
                           closing_rights_micro=current["rights"], check=state))
    return checks


def month_books(calendar, date_window, accounts, event_rows, issues):
    earned = groups(event_rows, lambda r: (r["model"], r["signal"]))
    paid = defaultdict(list)
    for row in event_rows:
        credit_day = row["expected_model_close"] if row["payment_view"] == "PAYMENT_RECORD_MISSING" else row["pay_date"]
        if credit_day in date_window:
            paid[row["model"], date_window[credit_day]].append(row)
    result, book_results = [], []
    for signal, window in calendar.items():
        end = window["end"]
        for model in MODELS:
            origin, credited = earned[model, signal], paid[model, signal]
            entries = dict(model=model, signal=signal, **{name: sum_money(r[name] for r in origin) for name in COMPONENTS})
            result.append(entries)
            unknown_dependency = any(r["model"] == model and r["signal"] <= signal and r["net_micro"] == UNKNOWN
                                     for r in event_rows)
            pay_total = UNKNOWN if unknown_dependency else sum_money(r["paid_micro"] for r in credited)
            carried = sum_money(r["paid_micro"] for r in credited if r["signal"] != signal)
            same = sum_money(r["paid_micro"] for r in credited if r["signal"] == signal)
            after_fill = sum_money(r["after_fill_micro"] for r in origin)
            after_error = sum_money(r["after_fill_error_micro"] for r in origin)
            open_at_cutoff = sum_money(r["net_micro"] for r in origin if r["payment_view"] == "OPEN_AT_CUTOFF")
            p_start, p_end = accounts[model, signal], accounts[model, end]
            pay_error = subtract(pay_total, entries["net_micro"])
            if pay_error != UNKNOWN and pay_error != p_start["rights"] - p_end["rights"]:
                issues.append(Issue("STOP", f"{model}/{signal}", "MONTHLY_TIMING_BRIDGE_MISMATCH").row)
            book_results.append(dict(model=model, signal=signal, end=end, nav_start_micro=p_start["nav"],
                                     nav_end_micro=p_end["nav"], accrued_micro=entries["net_micro"], after_fill_rule_micro=after_fill,
                                     initial_plus_target_micro=sum_money(r["initial_plus_target_micro"] for r in origin),
                                     after_fill_error_micro=after_error, pay_rule_micro=pay_total, pay_error_micro=pay_error,
                                     paid_from_earlier_month_micro=carried, paid_from_same_month_micro=same,
                                     rights_at_open_micro=p_start["rights"], rights_at_close_micro=p_end["rights"],
                                     current_origin_open_at_cutoff_micro=open_at_cutoff,
                                     unknown_right_events=sum(r["per_share_micro"] == UNKNOWN for r in origin)))
    return result, book_results


def pair_events(event_rows):
    result = []
    for (_, origin, sid), records in groups(event_rows, lambda r: (r["signal"], r["origin"], r["security_id"])).items():
        by_book = {r["model"]: r for r in records}
        for left, right in PAIRS:
            a, b = by_book[left], by_book[right]
            rate = a["per_share_micro"]
            result.append(dict(pair=f"{left}-{right}", signal=a["signal"], origin=origin, security_id=sid, symbol=a["symbol"],
                               left_micro=a["net_micro"], right_micro=b["net_micro"],
                               gap_micro=value(a["pretrade_shares"] - b["pretrade_shares"], rate),
                               after_fill_gap_micro=value(a["after_trade_shares"] - b["after_trade_shares"], rate),
                               after_fill_error_micro=value(a["filled_change"] - b["filled_change"], rate) if a["on_execution"] else 0))
    return result


def as_decimal(n):
    return Decimal(n.numerator) / Decimal(n.denominator)


def log_secant(left, right):
    with localcontext() as ctx:
        ctx.prec = 56
        if left == right:
            return Decimal(10_000) / as_decimal(left), Decimal(0)
        gap = as_decimal(left).ln() - as_decimal(right).ln()
        return Decimal(10_000) * gap / as_decimal(left - right), gap * Decimal(10_000)


def attribution_bp(left, right, v_left, v_right, multiplier):
    if UNKNOWN in (left, right):
        return UNKNOWN
    with localcontext() as ctx:
        ctx.prec = 56
        return str(as_decimal(Fraction(left, v_left) - Fraction(right, v_right)) * multiplier)


def monthly_pairs(calendar, books, event_pairs):
    result = []
    by_book = {(r["model"], r["signal"]): r for r in books}
    by_event = groups(event_pairs, lambda r: (r["pair"], r["signal"]))
    for s, w in calendar.items():
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            a, b = by_book[left, s], by_book[right, s]
            events = by_event[pair, s]
            start_a, start_b = a["nav_start_micro"], b["nav_start_micro"]
            need(min(start_a, start_b, a["nav_end_micro"], b["nav_end_micro"]) > 0, f"{pair}/{s}", "NONPOSITIVE_NAV_FOR_LOG")
            k, log_gap = log_secant(Fraction(a["nav_end_micro"], start_a), Fraction(b["nav_end_micro"], start_b))
            accrual = sum_money(r["gap_micro"] for r in events)
            after = sum_money(r["after_fill_gap_micro"] for r in events)
            after_error = sum_money(r["after_fill_error_micro"] for r in events)
            cash = subtract(a["pay_rule_micro"], b["pay_rule_micro"])
            log = {name: attribution_bp(a[col], b[col], start_a, start_b, k) for name, col in (
                ("accrued_log_bp", "accrued_micro"), ("after_fill_error_log_bp", "after_fill_error_micro"),
                ("pay_error_log_bp", "pay_error_micro"))}
            result.append(dict(pair=pair, signal=s, end=w["end"], accrued_micro=accrual,
                               after_fill_rule_micro=after, after_fill_error_micro=after_error,
                               pay_rule_micro=cash, pay_error_micro=subtract(cash, accrual),
                               total_log_gap_bp=str(log_gap), **log))
    return result


def concentration(event_pairs):
    """Точное свидетельство минимального числа общих исключений"""
    thresholds, witnesses = [], []
    for pair, events in groups(event_pairs, lambda row: row["pair"]).items():
        base = sum_money(r["gap_micro"] for r in events)
        ordered = []
        if base not in (0, UNKNOWN):
            orientation = 1 if base > 0 else -1
            ordered = sorted((r for r in events if orientation * r["gap_micro"] > 0),
                             key=lambda r: (-orientation * r["gap_micro"], r["origin"], r["security_id"]))
        for mode, strict in (("NO_ORIGINAL_SIGN", False), ("STRICT_REVERSAL", True)):
            total, before, chosen = 0, 0, None
            if base not in (0, UNKNOWN):
                for i, row in enumerate(ordered, 1):
                    before, total = total, total + orientation * row["gap_micro"]
                    if total > abs(base) or (not strict and total == abs(base)):
                        chosen = i
                        break
            state = (UNKNOWN if base == UNKNOWN else "ZERO_BASE" if base == 0 else "PROVED" if chosen is not None
                     else "IMPOSSIBLE")
            after = base - orientation * total if base not in (0, UNKNOWN) else base
            thresholds.append(dict(pair=pair, criterion=mode, status=state, initial_gap_micro=base,
                                   minimum_events=chosen if chosen is not None else "NONE",
                                   max_shift_with_one_fewer_micro=before if chosen is not None else "NA",
                                   witness_shift_micro=total if chosen is not None else "NA",
                                   gap_after_witness_micro=after if chosen is not None else "NA",
                                   max_possible_shift_micro=sum(abs(r["gap_micro"]) for r in ordered) if base != UNKNOWN else UNKNOWN))
            if chosen is not None:
                for i, row in enumerate(ordered[:chosen], 1):
                    witnesses.append(dict(criterion=mode, step=i, **row))
    return thresholds, witnesses


def analyze(folder, fixed):
    """Результат по книгам и месяцам с раздельной диагностикой прав и выплат"""
    issues, result, tables, summary = [], [], {}, {}
    try:
        calendar = windows()
        accounts, positions, date_window, prior = book_states(Path(fixed), calendar)
        basis = quantities_at_signal(Path(folder), Path(fixed), calendar, accounts, positions)
        terms, local_count = terms_at_origin(Path(folder), calendar, date_window, basis, issues)
        journal = saved_events(Path(fixed), date_window, terms)
        inferred = list(attribution(calendar, terms, basis, prior, positions, journal, issues))
        tables["event_attribution"] = inferred
        tables["daily_rights_check"] = reconcile_days(accounts, prior, inferred, journal, issues)
        result, tables["book_months"] = month_books(calendar, date_window, accounts, inferred, issues)
        pairs = pair_events(inferred)
        tables["pair_events"] = pairs
        tables["pair_months"] = monthly_pairs(calendar, tables["book_months"], pairs)
        tables["timing_cases"] = [r for r in inferred if r["payment_view"] != "PAID_IN_ORIGIN_MONTH"
                                  or r["after_fill_error_micro"] != 0]
        tables["concentration"], tables["concentration_witness"] = concentration(pairs)
        summary.update(book_months=len(result), decision_keys=len(basis), scoped_events=local_count, calendar_events=len(terms),
                       account_event_rows=len(journal), dates=len(date_window), unknown_term_events=sum(
                           r["rate"] == UNKNOWN for r in terms), unknown_month_components=sum(
                               r[field] == UNKNOWN for r in result for field in COMPONENTS),
                       actual_payment=UNKNOWN, actual_spendability=UNKNOWN)
    except Issue as err:
        issues.append(err.row)
    status = "STOP" if any(r["status"] == "STOP" for r in issues) else UNKNOWN if issues else "OK"
    return dict(status=status, rows=result, issues=issues, tables=tables, summary=summary)
