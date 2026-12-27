"""Статическая сверка прав, кассы и резервов на общем участке счета"""

import csv
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
R25 = "research/hq_reviews/r25"
ACTION_FILE = f"{R25}/results/terra_b/final/events.csv"
START, END = "2019-12-31", "2020-12-30"
MODELS = ("H", "B", "M")
CENT, MICRO, FEE = 10_000, 1_000_000, 3
DELAYS = (0, 1, 5, 20)
SCHEMAS = {
    "daily": "model date cash rights pending equity nav price earned fee buy sell",
    "positions": "model date security_id shares cents",
    "orders": "model signal date security_id order limit_cents close_cents fill fee_micro",
    "events": "model date security_id origin action amount_micro",
}


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.detail = {"key": key, "reason": reason}


def need(ok, key, reason, status="STOP"):
    if not ok:
        raise Issue(status, key, reason)


def iso(value, key):
    try:
        exact = date.fromisoformat(value).isoformat()
    except (ValueError, TypeError) as err:
        raise Issue("STOP", key, "INVALID_DATE") from err
    need(exact == value, key, "INVALID_DATE")
    return value


def number(row, field, key, low=None):
    raw = row[field]
    need(raw not in ("", "UNKNOWN"), f"{key}/{field}", "MISSING_VALUE", "UNKNOWN")
    try:
        value = int(raw)
    except ValueError as err:
        raise Issue("STOP", f"{key}/{field}", "EXPECTED_INTEGER") from err
    need(low is None or value >= low, f"{key}/{field}", "INVALID_SIGN")
    return value


def labeled_rows(path, end, schema=None):
    if not path.is_file():
        raise Issue("UNKNOWN", path.name, "MISSING_INPUT_FILE")
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        need("date" in header and len(header) == len(set(header)) and (schema is None or list(schema) == header),
             path.name, "SCHEMA_MISMATCH")
        day_col = header.index("date")
        for line, values in enumerate(reader, 2):
            key = f"{path.name}/{line}"
            need(day_col < len(values), key, "MISSING_ROW_DATE")
            day = iso(values[day_col], key)
            if day > end:
                continue
            need(len(values) == len(header), key, "INVALID_ROW_WIDTH")
            yield dict(zip(header, values, strict=True))


def calendar(root, end):
    sessions = list(labeled_rows(root / R25 / "inputs/sessions.csv", END, ("signal", "date")))
    full_days = [START, *(r["date"] for r in sessions)]
    need(full_days == sorted(set(full_days)), "calendar", "CALENDAR_ORDER_CONFLICT")
    days = [day for day in full_days if day <= end]
    decision_to_execution = {}
    for row in sessions:
        decision_to_execution.setdefault(row["signal"], row["date"])
    for signal, execution in decision_to_execution.items():
        i = bisect_left(full_days, execution)
        need(i > 0 and signal == full_days[i - 1], signal, "SIGNAL_EXECUTION_CALENDAR_MISMATCH")
    return days, decision_to_execution, dict(zip(full_days, full_days[1:]))


def source_terms(root, end):
    records = {}
    for row in labeled_rows(root / ACTION_FILE, end):
        day, sid = row["date"], row["security_id"]
        daily = records.setdefault(day, {})
        need(sid not in daily, f"{day}/{sid}", "CONFLICTING_EVENT_TERMS")
        daily[sid] = row
    return records


def stated_terms(row, key):
    if row is None:
        return None, None
    if not (row["event_type"] == "dividends" and row["usability"] == "CONDITIONAL"
            and row["source_status"] == "cash_amount_and_payable_supported" and row["basis_failure"] == row["cash_failure"] == "False"):
        return None, None
    try:
        value = Fraction(Decimal(row["cash_per_share_usd"])) * MICRO
    except (InvalidOperation, ValueError, OverflowError) as err:
        raise Issue("STOP", key, "INVALID_SOURCE_DIVIDEND") from err
    need(value.denominator == 1 and value >= 0, key, "INVALID_SOURCE_DIVIDEND")
    plan = iso(row["scheduled_date"], key)
    need(plan >= row["date"], key, "PAY_PLAN_BEFORE_ORIGIN")
    return value.numerator, plan


def by_fields(rows, fields, context):
    keyed = {}
    for row in rows:
        key = tuple(row[name] for name in fields)
        need(all(key), context, "EMPTY_KEY")
        need(key not in keyed, f"{context}/{'/'.join(key)}", "DUPLICATE_KEY")
        keyed[key] = row
    return keyed


def model_group(rows, day):
    groups = defaultdict(list)
    for row in rows:
        need(row["model"] in MODELS, f"{day}/{row['model']}", "UNKNOWN_BOOK")
        groups[row["model"]].append(row)
    return groups


def value_positions(rows, key):
    result = {}
    for (sid,), row in by_fields(rows, ("security_id",), f"{key}/positions").items():
        result[sid] = (number(row, "shares", key, 1), number(row, "cents", f"{key}/{sid}", 1))
    return result


def reserve_and_fills(rows, incoming, vals, key, signal):
    reserve = buy = sell = fee = 0
    positions = {sid: shares for sid, (shares, _) in incoming.items()}
    for (sid,), row in by_fields(rows, ("security_id",), f"{key}/orders").items():
        item = f"{key}/{sid}"
        need(row["signal"] == signal, item, "WRONG_SIGNAL_FOR_ORDER")
        submitted = number(row, "order", item)
        fill = number(row, "fill", item)
        limit = number(row, "limit_cents", item, 1)
        charge = number(row, "fee_micro", item, 0)
        need(submitted != 0 and abs(fill) <= abs(submitted) and submitted * fill >= 0, item, "ORDER_FILL_CONFLICT")
        reserve += max(submitted, 0) * limit * (CENT + FEE)
        if fill:
            close = number(row, "close_cents", item, 1)
            need(charge == abs(fill) * close * FEE, item, "FEE_MISMATCH")
            positions[sid] = positions.get(sid, 0) + fill
            need(positions[sid] >= 0, item, "NEGATIVE_POSITION")
            buy += max(fill, 0) * close * CENT
            sell += max(-fill, 0) * close * CENT
        else:
            need(charge == 0, item, "FEE_WITHOUT_FILL")
        fee += charge
    need(rows or not (vals["buy"] or vals["sell"] or vals["fee"]), f"{key}/orders", "MISSING_EXECUTED_ORDERS", "UNKNOWN")
    need((buy, sell, fee) == (vals["buy"], vals["sell"], vals["fee"]), key, "ORDER_TOTALS_MISMATCH")
    return reserve, {sid: shares for sid, shares in positions.items() if shares}


def unknown_entitlement(model, sid, day, shares):
    return dict(model=model, security_id=sid, origin=day, pretrade_shares=shares, per_share_micro="UNKNOWN",
                amount_micro="UNKNOWN", view="NO_HOLDING_UNKNOWN_TERMS", plan="UNKNOWN", pay_date="UNKNOWN",
                first_later_open="UNKNOWN", actual_payment="UNKNOWN", actual_spendability="UNKNOWN")


def income_day(rows, old, incoming, terms, days, day, model):
    key_prefix = f"{model}/{day}"
    rights = old.copy()
    grants, paid, unknown = [], [], []
    keyed = by_fields(rows, ("action", "security_id", "origin"), f"{key_prefix}/events")
    for sid in sorted(terms.keys() & incoming.keys()):
        need(("EARN", sid, day) in keyed or ("NO_HOLDING_UNKNOWN_TERMS", sid, day) in keyed,
             f"{key_prefix}/{sid}/{day}", "MISSING_HELD_SOURCE_EVENT", "UNKNOWN")
    for (action, sid, origin), row in keyed.items():
        key = f"{key_prefix}/{sid}/{origin}"
        need(iso(origin, key) <= day, key, "ORIGIN_AFTER_RECORD_DATE")
        need(action in ("EARN", "PAY_AFTER_TRADE", "NO_HOLDING_UNKNOWN_TERMS"), key, "UNKNOWN_EVENT_ACTION")
        if action == "PAY_AFTER_TRADE":
            continue
        need(origin == day and (sid, origin) not in rights, key, "REPEATED_OR_WRONG_ORIGIN")
        shares = incoming.get(sid, (0, 0))[0]
        if action == "NO_HOLDING_UNKNOWN_TERMS":
            need(shares == 0, key, "UNRESOLVED_EVENT_WITH_HOLDING", "UNKNOWN")
            need(row["amount_micro"] == "UNKNOWN" and ("EARN", sid, origin) not in keyed, key, "INCONSISTENT_UNRESOLVED_EVENT")
            unknown.append(unknown_entitlement(model, sid, day, shares))
            continue
        raw = terms.get(sid)
        rate, plan = stated_terms(raw, key)
        amount = number(row, "amount_micro", key, 0)
        if raw is not None and rate is None:
            raise Issue("UNKNOWN", key, "UNRESOLVED_ORIGIN_TERMS")
        if rate is not None:
            need(shares * rate == amount, key, "DIVIDEND_AMOUNT_MISMATCH")
        else:
            need(shares != 0 or amount == 0, key, "AWARD_WITHOUT_POSITION")
            if shares:
                rate = Fraction(amount, shares)
                rate = rate.numerator if rate.denominator == 1 else str(rate)
        right = dict(model=model, security_id=sid, origin=origin, pretrade_shares=shares,
                     per_share_micro=rate if rate is not None else "UNKNOWN", amount_micro=amount,
                     view="EARN", plan=plan or "UNKNOWN", pay_date="UNKNOWN", first_later_open="UNKNOWN",
                     actual_payment="UNKNOWN", actual_spendability="UNKNOWN")
        rights[sid, origin] = right
        grants.append(right)
    for (action, sid, origin), row in keyed.items():
        if action != "PAY_AFTER_TRADE":
            continue
        key = f"{key_prefix}/{sid}/{origin}"
        need((sid, origin) in rights, key, "PAYMENT_WITHOUT_OPEN_RIGHT")
        right = rights.pop((sid, origin))
        need(right["amount_micro"] == number(row, "amount_micro", key, 0), key, "PAYMENT_AMOUNT_MISMATCH")
        if right["plan"] != "UNKNOWN":
            due = bisect_left(days, right["plan"])
            need(due < len(days) and days[due] == day, key, "PAYMENT_OUTSIDE_PLAN_CLOSE")
        paid.append(dict(right, pay_date=day))
    for (sid, origin), right in rights.items():
        if right["plan"] != "UNKNOWN":
            need(right["plan"] > day, f"{key_prefix}/{sid}/{origin}", "MISSING_DUE_PAYMENT", "UNKNOWN")
    return rights, grants, paid, unknown


def inspect_day(day, data, terms, days, executions, prior):
    groups = {name: model_group(index.get(day, []), day) for name, index in data.items()}
    states, balances, awards, payments, unpriced, submissions = {}, [], [], [], [], []
    for model in MODELS:
        prefix = f"{model}/{day}"
        daily = groups["daily"][model]
        need(bool(daily), f"{prefix}/daily", "MISSING_BOOK_DATE", "UNKNOWN")
        need(len(daily) == 1, f"{prefix}/daily", "DUPLICATE_BOOK_DATE")
        vals = {field: number(daily[0], field, prefix, None if field == "price" else 0)
                for field in SCHEMAS["daily"].split()[2:]}
        pos = value_positions(groups["positions"][model], prefix)
        equity = sum(shares * cents * CENT for shares, cents in pos.values())
        need(vals["equity"] == equity, f"{prefix}/positions", "MISSING_OR_INCONSISTENT_EQUITY", "UNKNOWN" if equity < vals["equity"] else "STOP")
        need(vals["nav"] == vals["cash"] + vals["rights"] + vals["pending"] + equity, prefix, "NAV_COMPONENTS_MISMATCH")
        if prior:
            prev, old_pos, old_rights = prior[model]
            reserve, projected = reserve_and_fills(groups["orders"][model], old_pos, vals, prefix, executions.get(day))
            need(projected == {sid: q for sid, (q, _) in pos.items()}, prefix, "POSITION_CHANGE_WITHOUT_MATCHING_FILL")
            rights, grant, pay, unknown = income_day(groups["events"][model], old_rights, old_pos, terms.get(day, {}), days, day, model)
            earned, paid = sum(r["amount_micro"] for r in grant), sum(r["amount_micro"] for r in pay)
            need(vals["earned"] == earned and vals["rights"] == sum(r["amount_micro"] for r in rights.values()),
                 f"{prefix}/events", "MISSING_OR_CONFLICTING_RIGHTS_LEDGER", "UNKNOWN" if earned < vals["earned"] else "STOP")
            expected_cash_pending = prev["cash"] + prev["pending"] + vals["sell"] - vals["buy"] - vals["fee"] + paid
            need(vals["cash"] + vals["pending"] == expected_cash_pending, prefix, "CASH_PENDING_FLOW_MISMATCH")
            if day in executions:
                need(reserve <= prev["cash"], f"{prefix}/reserve", "BASE_RESERVE_ABOVE_SIGNAL_CASH")
                submissions.append(dict(model=model, signal=executions[day], execution=day, cash_micro=prev["cash"],
                                        reserve_micro=reserve, submitted=len(groups["orders"][model])))
            awards.extend(grant)
            payments.extend(pay)
            unpriced.extend(unknown)
        else:
            need(not any(groups[name][model] for name in ("orders", "events")) and
                 not any(vals[k] for k in ("rights", "pending", "fee", "buy", "sell", "earned", "price")),
                 prefix, "UNEXPLAINED_OPENING_FLOWS")
            rights, paid = {}, 0
        states[model] = vals, pos, rights
        balances.append(dict(model=model, date=day, cash_micro=vals["cash"], equity_micro=equity,
                             open_rights_micro=vals["rights"], pending_sales_micro=vals["pending"], nav_micro=vals["nav"],
                             nav_less_cash_micro=vals["nav"] - vals["cash"], earned_micro=vals["earned"], paid_micro=paid,
                             actual_spendability="UNKNOWN"))
    origin_sets = {m: {(r["security_id"], r["origin"]) for r in (*awards, *unpriced) if r["model"] == m} for m in MODELS}
    if any(origin_sets.values()):
        universe = set().union(*origin_sets.values())
        for m, keys in origin_sets.items():
            missing = sorted(universe - keys)
            if missing:
                sid, origin = missing[0]
                raise Issue("UNKNOWN", f"{m}/{origin}/{sid}", "MISSING_BOOK_EVENT")
    return states, balances, awards, payments, unpriced, submissions


def shift_reserve(submissions, payments, index):
    received = defaultdict(list)
    for row in payments:
        if row["amount_micro"]:
            received[row["model"]].append((index[row["pay_date"]], row["amount_micro"]))

    scenarios, thresholds, changes = [], [], []
    breached = set()
    for package in submissions:
        model, signal = package["model"], package["signal"]
        at = index[signal]
        cash, reserve = package["cash_micro"], package["reserve_micro"]
        steps = Counter()
        for paid_at, amount in received[model]:
            if paid_at <= at:
                steps[at - paid_at + 1] += amount
        points = sorted(steps.items())
        all_held = sum(steps.values())
        held = 0
        first = None
        for delay, increment in points:
            held += increment
            slack = cash - reserve - held
            if slack < 0 and first is None:
                first = delay
            changes.append(dict(model=model, signal=signal, delay_sessions=delay, incremental_held_micro=increment,
                                held_micro=held, slack_micro=slack))
        thresholds.append(dict(**package, base_slack_micro=cash - reserve, all_held_micro=all_held,
                               all_held_slack_micro=cash - reserve - all_held,
                               first_deficit_delay_sessions=first if first is not None else "NONE",
                               proof="FIRST_NEGATIVE_STEP" if first is not None else "NONNEGATIVE_WITH_ALL_HELD"))
        for delay in DELAYS:
            lost = sum(amount for step, amount in points if step <= delay)
            slack = cash - reserve - lost
            state = "FUNDED" if slack >= 0 else "DEFICIT"
            key = model, delay
            if key in breached:
                state = "SENSITIVITY_AFTER_BREACH"
            elif slack < 0:
                breached.add(key)
            scenarios.append(dict(**package, delay_sessions=delay, lost_cash_micro=lost,
                                  cash_after_delay_micro=cash - lost, slack_micro=slack, funding=state))
    return scenarios, thresholds, changes


def payment_views(days, signals, next_open, grants, payments, unpriced):
    index = {day: i for i, day in enumerate(days)}
    observed = {(row["model"], row["security_id"], row["origin"]): row["pay_date"] for row in payments}
    rights, per_right = [], []
    paid_or_open = defaultdict(Counter)
    for right in grants:
        model, sid, origin = right["model"], right["security_id"], right["origin"]
        plan = right["plan"]
        payment = observed.get((model, sid, origin))
        pay_index = index[payment] if payment else len(days)
        signal_index = bisect_left(signals, payment) if payment else len(signals)
        eligible = signals[signal_index] if signal_index < len(signals) else "OUTSIDE_PREFIX"
        first_open = next_open.get(payment, "OUTSIDE_CALENDAR") if payment else "UNKNOWN"
        state = "PLAN_CLOSE" if payment and plan != "UNKNOWN" else "INPUT_PAYMENT" if payment else "OPEN_AT_CUTOFF"
        rights.append(dict(right, pay_date=payment or "UNKNOWN", first_later_open=first_open,
                           first_eligible_signal=eligible if payment else "UNKNOWN", payment_view=state))
        for delay in DELAYS:
            start_index = index[origin]
            end_index = min(pay_index + delay, len(days))
            sessions = end_index - start_index
            exposure = right["amount_micro"] * sessions
            paid_or_open[model][delay] += exposure
            per_right.append(dict(model=model, security_id=sid, origin=origin, delay_sessions=delay,
                                 amount_micro=right["amount_micro"], observed_sessions=sessions,
                                 exposure_micro_usd_sessions=exposure,
                                 extra_vs_base_micro_usd_sessions=right["amount_micro"] * (end_index - pay_index),
                                 right_at_cutoff="OPEN" if end_index == len(days) else "PAID",
                                 modeled_shifted_close=days[end_index] if end_index < len(days) else "OUTSIDE_PREFIX"))
    rights.extend(dict(row, first_eligible_signal="UNKNOWN", payment_view="NO_POSITION_UNKNOWN_TERMS") for row in unpriced)
    rights.sort(key=lambda r: (r["origin"], r["security_id"], r["model"]))
    per_right.sort(key=lambda r: (r["origin"], r["security_id"], r["model"], r["delay_sessions"]))
    totals = [dict(model=m, delay_sessions=d, exposure_micro_usd_sessions=paid_or_open[m][d],
                   extra_vs_base_micro_usd_sessions=paid_or_open[m][d] - paid_or_open[m][0])
              for m in MODELS for d in DELAYS] if days else []
    return rights, per_right, totals


def report(status, accepted, issues, balances, grants, payments, unpriced, submissions, decisions, next_open, requested):
    signals = [signal for signal in decisions if accepted and signal <= accepted[-1]]
    risks, thresholds, changes = shift_reserve(submissions, payments, {day: i for i, day in enumerate(accepted)})
    rights, right_exposure, exposures = payment_views(accepted, signals, next_open, grants, payments, unpriced)
    terminal = {row["model"]: row for row in balances if row["date"] == accepted[-1]} if accepted else {}
    minimum = min(thresholds, key=lambda row: row["all_held_slack_micro"], default=None)
    summary = dict(requested_end=requested, status_scope="CONDITIONAL_MODEL", actual_spendability="UNKNOWN",
                   actual_payment="UNKNOWN", order_coverage="AS_SUPPLIED", dates=len(accepted), valuation_rows=len(balances),
                   submitted_orders=sum(row["submitted"] for row in submissions),
                   book_decisions=len(submissions), earned_rows=len(grants), paid_rows=len(payments),
                   no_holding_unknown_terms_rows=len(unpriced), terminal=terminal,
                   signals_with_accepted_execution=list(dict.fromkeys(r["signal"] for r in submissions)),
                   signals_without_execution_in_prefix=[s for s in signals if decisions[s] > accepted[-1]],
                   smallest_all_held_reserve=minimum,
                   share_rights_exposure_base_micro_usd_sessions={m: sum(r["open_rights_micro"] for r in balances
                                                                          if r["model"] == m) for m in MODELS})
    for row in exposures:
        if row["delay_sessions"] == 0:
            need(row["exposure_micro_usd_sessions"] == summary["share_rights_exposure_base_micro_usd_sessions"][row["model"]],
                 row["model"], "BASE_RIGHTS_EXPOSURE_MISMATCH")
    return dict(status=status, end=accepted[-1] if accepted else None, issues=issues, summary=summary,
                rows=dict(daily_liquidity=balances, event_rights=rights, cash_scenarios=risks, reserve_thresholds=thresholds,
                          delay_breakpoints=changes, event_exposure=right_exposure, exposure_by_book=exposures))


def analyze(folder, end):
    """Проверить общий непрерывный срез четырех CSV и оценить задержку выплат"""
    accepted, balances, grants, payments, unpriced, submissions = [], [], [], [], [], []
    decisions, next_open, prior = {}, {}, {}
    detail, status = [], "OK"
    try:
        iso(end, "end")
        need(START <= end <= END, "end", "END_OUTSIDE_AUTHORIZED_SCOPE")
        days, decisions, next_open = calendar(ROOT, end)
        terms = source_terms(ROOT, end)
        indices = {}
        for name, schema in SCHEMAS.items():
            by_date = defaultdict(list)
            for row in labeled_rows(Path(folder) / f"{name}.csv", end, schema.split()):
                by_date[row["date"]].append(row)
            indices[name] = by_date
        expected = set(days)
        available = set().union(*(set(index) for index in indices.values()))
        executions = {execution: signal for signal, execution in decisions.items()}
        for day in sorted(expected | available):
            need(day in expected, day, "DATE_OUTSIDE_CALENDAR")
            prior, values, earn, pay, unknown, deals = inspect_day(day, indices, terms, days, executions, prior)
            accepted.append(day)
            balances.extend(values)
            grants.extend(earn)
            payments.extend(pay)
            unpriced.extend(unknown)
            submissions.extend(deals)
        need(end in expected, end, "REQUESTED_DATE_NOT_A_SESSION", "UNKNOWN")
    except Issue as err:
        detail, status = [err.detail], err.status
    return report(status, accepted, detail, balances, grants, payments, unpriced, submissions, decisions, next_open, end)
