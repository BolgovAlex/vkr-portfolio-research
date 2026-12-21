"""Дневной счет R22 с проверкой независимой описи пакета."""
import argparse
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))
sys.path.insert(0, str(HERE))

from research.hq_reviews.r21.results.sol_2 import run as r21
from research.hq_reviews.r22 import packets
import packet_gate

ledger = r21.ledger
ORIGIN, SIGNALS, CLOSES, MARKS = r21.ORIGIN, r21.SIGNALS, r21.CLOSES, r21.MARKS
PACKETS, ORDERS, FILLS, COST, EVENTS, PLANS = (
    "packets.csv", "orders.csv", "fills.csv", "expected_cost.csv", "events.csv", "planned_dates.csv",
)
PACKET_HEADER = (*packets.PACKAGE, "order_count", "orders_sha256")
PLAN_HEADER = ("origin", "security_id", "scheduled_date")
SIGNAL_RIGHTS = ("model", "signal", "security_id", "origin", "scheduled_date", "amount_usd")
ENDING_RIGHTS = ("model", "security_id", "origin", "scheduled_date", "amount_usd")
CHECK_HEADER = (*packets.PACKAGE, "phase", "order_count", "settled_usd", "reserve_usd", "buy_spent_usd",
                "sale_pending_usd", "remaining_usd")


@dataclass
class Outcome:
    daily: list = field(default_factory=list)
    states: list = field(default_factory=list)
    holdings: list = field(default_factory=list)
    signal_rights: list = field(default_factory=list)
    ending_rights: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)

    def rejected(self, exc, model=None, day=None, phase="input"):
        detail = {**exc.detail, "phase": phase}
        if model is not None:
            detail["model"] = model
        if day is not None:
            detail["affected_date"] = day
        self.diagnostics.append(detail)


@dataclass
class Inputs:
    dates: list
    execution: dict
    manifests: dict
    orders: dict
    fills: dict
    fees: dict
    events: dict
    plans: dict
    plan_conflicts: dict
    signals: dict
    signal_conflicts: dict
    closes: dict
    close_conflicts: dict
    stop_before_accounting: dict
    stop_before_submission: dict


def grouped(directory, name, fields, phase_date, allowed, result, blocked, *, between=False):
    projected = r21.grouped_book(directory, name, fields, phase_date, allowed, result, blocked,
                                 payments_between_sessions=between)
    return {key: [dict(zip(fields, row)) for row in rows] for key, rows in projected.items()}


def load(directory, result):
    dates = r21.read_window(directory)
    next_session = dict(zip(dates, dates[1:]))
    execution = {day: next_session[day] for day in SIGNALS if day in next_session}
    execution_days = list(execution.values())
    submit_days = list(execution)
    submission_errors, accounting_errors = {}, {}
    manifests = grouped(directory, PACKETS, PACKET_HEADER, "signal", submit_days, result, submission_errors)
    orders = grouped(directory, ORDERS, packets.FIELDS, "signal", submit_days, result, submission_errors)
    fills = grouped(directory, FILLS, r21.FILL_HEADER, "execution", execution_days, result, accounting_errors)
    fees = grouped(directory, COST, r21.COST_HEADER, "execution", execution_days, result, accounting_errors)
    events = grouped(directory, EVENTS, r21.EVENT_HEADER, "date", dates, result, accounting_errors, between=True)
    plans, plan_conflicts = r21.grouped_market(directory, PLANS, PLAN_HEADER, dates[1:], result)
    signals, signal_conflicts = r21.grouped_market(directory, MARKS, r21.SIGNAL_HEADER, SIGNALS, result)
    closes, close_conflicts = r21.grouped_market(directory, CLOSES, r21.CLOSE_HEADER, dates[1:], result)
    return Inputs(dates, execution, manifests, orders, fills, fees, events, plans, plan_conflicts,
                  signals, signal_conflicts, closes, close_conflicts, accounting_errors, submission_errors)


def exact_signal(day, rows, conflicts, held):
    key = {"signal": day}
    require = ledger.require
    require(not conflicts, MARKS, {**key, "security_id": min(conflicts, default="")}, "ambiguous_signal_quotes")
    require(bool(rows), MARKS, key, "missing_signal_universe", "UNKNOWN")
    expected = datetime.fromisoformat(f"{day}T23:00:00+00:00")
    quotes = {}
    for sid, (active, timestamp, execution, price) in sorted(rows.items()):
        this = {**key, "security_id": sid}
        require(active in ("0", "1"), MARKS, this, "unconfirmed_active_flag",
                "UNKNOWN" if active in ("", "UNKNOWN") else "STOP")
        require(timestamp not in ("", "UNKNOWN") and execution not in ("", "UNKNOWN"),
                MARKS, this, "missing_signal_time_or_next_session", "UNKNOWN")
        try:
            signal_at = datetime.fromisoformat(timestamp)
        except ValueError as exc:
            raise ledger.Rejected("STOP", MARKS, this, "invalid_signal_timestamp") from exc
        require(signal_at.utcoffset() == timedelta(0) and signal_at == expected
                and execution == ledger.EXECUTION[day], MARKS, this, "signal_time_or_next_session_mismatch")
        p = None
        if active == "1" or sid in held:
            p = ledger.exact(price, MARKS, this, "mark_usd")
            require(p > 0, MARKS, this, "nonpositive_signal_mark")
        quotes[sid] = active == "1", p
    return quotes


def emit_signal(result, account, daily, quotes, due):
    book, day, cash, pending, rights, equity, nav = daily
    key = {"model": book, "signal": day}
    active = {sid for sid, (enabled, _) in quotes.items() if enabled}
    lots, marked = [], ledger.ZERO
    for sid in sorted(active | account.held.keys()):
        ledger.require(sid in quotes, MARKS, {**key, "security_id": sid}, "missing_signal_mark_for_held_exit",
                       "UNKNOWN")
        price = quotes[sid][1]
        q = account.held.get(sid, 0)
        lots.append((book, day, sid, q, ledger.amount_text(price)))
        marked += q * price
    ledger.require(marked == equity, MARKS, key, "signal_equity_differs_from_dated_close")
    state = (book, day, *(ledger.amount_text(v) for v in (nav, cash, pending, rights)))
    result.states.append(state)
    result.holdings.extend(lots)
    result.signal_rights.extend(
        (book, day, sid, origin, due[sid, origin], ledger.amount_text(amount))
        for (sid, origin), amount in sorted(account.claims.items())
    )


def scheduled(day, book, rows, conflict, dates):
    plan = {}
    for sid, (planned,) in sorted(rows.items()):
        key = {"model": book, "origin": day, "security_id": sid}
        ledger.require(sid not in conflict, PLANS, key, "duplicate_key")
        ledger.require(planned not in ("", "UNKNOWN"), PLANS, key, "missing_scheduled_date", "UNKNOWN")
        ledger.require(day in dates and r21.iso(planned, PLANS, key) and planned >= day,
                       PLANS, key, "invalid_planned_date")
        plan[sid, day] = planned
    return plan


def event_flows(account, book, day, rows, plan, due):
    created, payments, keys = {}, {}, set()
    for row in rows:
        key = {x: row[x] for x in ledger.EVENT_KEY}
        event = tuple(key.values())
        _, when, sid, kind, origin = event
        ledger.require(all(row[x] and row[x] != "UNKNOWN" for x in ledger.EVENT_KEY),
                       EVENTS, key, "unconfirmed_event_key", "UNKNOWN")
        ledger.require(all(x == x.strip() for x in event), EVENTS, key, "invalid_event_key")
        ledger.require(event not in keys, EVENTS, key, "duplicate_key")
        keys.add(event)
        right = sid, origin
        entry = key, right, row["amount_usd"]
        if kind == ledger.ENTITLEMENT:
            ledger.require(origin == when == day, EVENTS, key, "invalid_entitlement_date")
            ledger.require(right in plan, PLANS, key, "missing_entitlement_plan", "UNKNOWN")
            created[right] = entry
        else:
            ledger.require(kind == ledger.PAYMENT, EVENTS, key, "unsupported_event")
            payments[right] = entry
    missing = plan.keys() - created.keys()
    if missing:
        sid, origin = min(missing)
        raise ledger.Rejected("UNKNOWN", EVENTS, {"model": book, "date": day, "security_id": sid,
                                                "type": ledger.ENTITLEMENT, "origin": origin},
                              "missing_planned_entitlement")
    try:
        # Используем принятую в R21 проводку, включая открытую запись явного нуля
        r21.accrue(account, created.values())
    except ledger.Rejected as exc:
        exc.detail["source"] = EVENTS
        raise
    due.update(plan)
    for right, (key, _, _) in payments.items():
        ledger.require(right not in account.paid, EVENTS, key, "dividend_paid_twice")
        ledger.require(right in account.claims, EVENTS, key, "dividend_without_entitlement")
        ledger.require(due[right] == day, EVENTS, key, "payment_date_differs_from_plan")
    missing = {right for right in account.claims if due[right] == day} - payments.keys()
    if missing:
        sid, origin = min(missing)
        raise ledger.Rejected("UNKNOWN", EVENTS, {"model": book, "date": day, "security_id": sid,
                                                "type": ledger.PAYMENT, "origin": origin},
                              "missing_planned_payment")
    return payments.values()


def check_row(packet, phase, spent=None, proceeds=None, cash=None):
    if phase == "signal":
        cash = packet.settled
    remaining = cash - (packet.reserved if spent is None else spent)
    num = ledger.amount_text
    return (*packet.key, phase, len(packet.orders), num(cash), num(packet.reserved),
            "" if spent is None else num(spent), "" if proceeds is None else num(proceeds), num(remaining))


def timeline(dates):
    day, end = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
    while day <= end:
        yield day.isoformat()
        day += timedelta(days=1)


def replay(directory):
    result = Outcome()
    inputs = load(directory, result)
    books = {name: ledger.Account() for name in ledger.BOOKS}
    maturity = {name: {} for name in books}
    certified, stopped = {}, set()
    execution_signal = {execution: signal for signal, execution in inputs.execution.items()}
    for day in timeline(inputs.dates):
        is_session = day in inputs.dates
        for book, account in books.items():
            stop_day = inputs.stop_before_accounting.get(book)
            if book in stopped or (stop_day is not None and day >= stop_day):
                stopped.add(book)
                continue
            key, due = (book, day), maturity[book]
            phase = "events"
            try:
                plan = scheduled(day, book, inputs.plans.get(day, {}), inputs.plan_conflicts.get(day, ()),
                                 inputs.dates)
                pay = event_flows(account, book, day, inputs.events.get(key, ()), plan, due)
                if day in execution_signal:
                    phase = "execution"
                    packet = certified.get(key)
                    ledger.require(packet is not None, PACKETS,
                                    dict(zip(packets.PACKAGE, (book, execution_signal[day], day))),
                                    "missing_validated_submission", "UNKNOWN")
                    conflicts = inputs.close_conflicts.get(day, ())
                    for order in packet.orders:
                        sid = order["security_id"]
                        ledger.require(sid not in conflicts, CLOSES, {"model":book, "date":day, "security_id":sid},
                                       "duplicate_key")
                    execution = packet_gate.execution(packet, inputs.fills.get(key, ()), inputs.fees.get(key, ()),
                                                      inputs.closes.get(day, {}), account.settled, account.held)
                    account.execute(execution.trades)
                    result.checks.append(check_row(packet, "execution", execution.buy_spent,
                                                   execution.sale_pending, execution.settled))
                phase = "payment"
                account.pay(pay)
                if not is_session:
                    continue
                phase = "close"
                daily = r21.dated_equity(account, book, day, inputs.closes.get(day, {}),
                                         inputs.close_conflicts.get(day, ()))
            except ledger.Rejected as exc:
                exc.detail["source"] = {ledger.FILLS: FILLS, ledger.EVENTS: EVENTS}.get(
                    exc.detail["source"], exc.detail["source"])
                result.rejected(exc, book, day, phase)
                stopped.add(book)
                continue
            result.daily.append(daily)
            if day not in SIGNALS:
                continue
            try:
                quotes = exact_signal(day, inputs.signals.get(day, {}), inputs.signal_conflicts.get(day, ()), account.held)
                emit_signal(result, account, daily, quotes, due)
            except ledger.Rejected as exc:
                result.rejected(exc, book, day, "signal_state")
                if day in inputs.execution:
                    stopped.add(book)
                continue
            if day not in inputs.execution:
                continue
            execution = inputs.execution[day]
            block = inputs.stop_before_submission.get(book)
            if block is not None and day >= block:
                stopped.add(book)
                continue
            try:
                packet = packet_gate.certify((book, day, execution), inputs.manifests.get(key, ()),
                                             inputs.orders.get(key, ()), account.held, quotes, account.settled)
            except ledger.Rejected as exc:
                result.rejected(exc, book, day, "signal_reserve")
                stopped.add(book)
                continue
            certified[book, execution] = packet
            result.checks.append(check_row(packet, "signal"))

    for book in sorted(books.keys() - stopped):
        account = books[book]
        for (sid, origin), amount in sorted(account.claims.items()):
            result.ending_rights.append((book, sid, origin, maturity[book][sid, origin], ledger.amount_text(amount)))
    return result


def write_output(out, result):
    ledger.write_output(out, result.daily)
    for name, header, rows in (
        ("state.csv", r21.STATE_HEADER, result.states),
        ("holdings.csv", r21.HOLDING_HEADER, result.holdings),
        ("planned_open_rights.csv", SIGNAL_RIGHTS, sorted(result.signal_rights)),
        ("open_rights.csv", ENDING_RIGHTS, result.ending_rights),
        ("packet_checks.csv", CHECK_HEADER, result.checks),
    ):
        r21.write_csv(out / name, header, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.mkdir(parents=True)
    except OSError:
        return ledger.report_rejection({"status":"STOP", "source":"output", "key":{},
                                        "reason":"new_output_directory_required"})
    try:
        result = replay(args.input)
        write_output(args.output, result)
    except ledger.Rejected as exc:
        return ledger.report_rejection(exc.detail, args.output)
    except OSError:
        return ledger.report_rejection({"status":"STOP", "source":"output", "key":{},
                                        "reason":"io_failed"}, args.output)
    if result.diagnostics:
        record = {"status": "STOP" if any(r["status"] == "STOP" for r in result.diagnostics) else "UNKNOWN",
                  "diagnostics": result.diagnostics,
                  "rows_retained": {name:len(getattr(result, name)) for name in
                                    ("daily","states","holdings","signal_rights","ending_rights","checks")}}
        line = json.dumps(record, ensure_ascii=False)
        (args.output / "diagnostic.json").write_text(line + "\n", encoding="utf-8")
        print(line, file=sys.stderr)
        return 1
    print(f"PASS R22 Sol 2 daily={len(result.daily)} state={len(result.states)} holdings={len(result.holdings)} "
          f"signal_rights={len(result.signal_rights)} open_rights={len(result.ending_rights)} checks={len(result.checks)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
