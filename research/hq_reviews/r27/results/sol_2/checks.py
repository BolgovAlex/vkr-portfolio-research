"""Авторские проверки изолированных окон и отказов на границе учета"""

from dataclasses import replace
import json

from research.hq_reviews.r22 import packets
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

from .inputs import FE, JAN, START, require, seal_files, trusted
from .window import Close, DatedSession, FILL_FIELDS, SignalData, encode_csv, execute_window


TEST_STOCK = "TEST.EXIT"
MRK = "CUSIP.58933Y105"
CASE_FIELDS = (
    "case", "kind", "model", "mode", "signal", "execution", "boundary", "through", "sessions", "rows", "status",
    "action", "reason", "security_id", "next_signal", "fe_shares", "cash_usd", "pending_usd", "rights_usd",
    "equity_usd", "nav_usd", "queue_count", "first_queued_due", "first_queued_open", "rights_count",
    "first_planned_payment", "from_snapshot_sha256", "snapshot_sha256",
)


def evidence(label, kind, window, result, start_sha, detail=None):
    if result is None:
        return dict(case=label, kind=kind, mode=window.mode, boundary=window.boundary, **window.key,
                    through=detail.get("date", window.execution), status=detail["status"],
                    action=detail["action"], reason=detail["reason"], security_id=detail.get("security_id", ""),
                    from_snapshot_sha256=start_sha)
    last = result.daily[-1]
    mark = next((r["held_shares"] for r in result.next_decision.holdings if r["security_id"] == FE), "") if (
        result.next_decision is not None
    ) else ""
    issue = detail or (result.issues[0] if result.issues else {})
    queue, rights = result.checkpoint["queue"], result.checkpoint["rights"]
    return dict(zip(CASE_FIELDS, (
        label, kind, window.model, window.mode, window.signal, window.execution, window.boundary, last.date,
        result.sessions_processed, len(result.daily), issue.get("status", "PASS"), issue.get("action", ""),
        issue.get("reason", ""), issue.get("security_id", ""),
        result.next_decision.state["signal"] if result.next_decision else "", mark,
        last.settled, last.unsettled, last.rights, last.equity, last.nav, len(queue),
        min((row["due"] for row in queue if row["due"]), default=""),
        min((row["release"] for row in queue if row["release"]), default=""), len(rights),
        min((row["planned"] for row in rights), default=""), start_sha, result.checkpoint_sha256,
    )))


def expect(status, reason, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ledger.LedgerError as exc:
        require(exc.issue["status"] == status and exc.issue["reason"] == reason,
                "test", "unexpected_refusal", model=exc.issue.get("model", ""))
        return exc.issue
    raise AssertionError(f"expected {status} {reason}")


def sample_order(w, sid, submitted, filled, *, held, close="100", limit="100"):
    order = dict(**w.key, security_id=sid, held_at_signal=str(held), signed_order=str(submitted),
                 signal_mark_usd=limit, order_limit_usd=limit)
    price = ledger.money(close)
    fill = dict(**w.key, security_id=sid, archived_fill=str(filled), fill_price_usd=close,
                commission_usd=ledger.text(abs(filled) * price * ledger.RATE))
    return order, fill


def days(w, calendar, last, *, price_by_sid=None, events=None):
    quotes = price_by_sid or {}
    return tuple(
        DatedSession(d, tuple(Close(w.signal, d, sid, price, "PASS") for sid, price in sorted(quotes.items())),
                     tuple((events or {}).get(d, ())), True)
        for d in calendar.sessions if w.signal < d <= last
    )


def artificial_signal(spec, retained_price=None):
    signal, execution = spec["signal"], spec["execution"]
    universe, marks = [], []
    for sid, active, ordinal in (
        *((f"TEST.ACTIVE.{i:02}", "1", str(i)) for i in range(1, 17)), (TEST_STOCK, "0", ""),
    ):
        if sid == TEST_STOCK and retained_price is None:
            continue
        row = dict(signal=signal, security_id=sid, active=active, ordinal=ordinal)
        universe.append(row)
        marks.append(dict(
            **row, universe_status="PASS", admission="CONDITIONAL", nominal_mark_admitted="1",
            mark_status="conditional_nominal_close", signal_at_utc=signal+"T23:00:00+00:00",
            latest_anchor_published_at_utc=signal+"T21:00:00+00:00", next_session=execution,
            mark_usd=retained_price if sid == TEST_STOCK else "100",
        ))
    return SignalData(spec, tuple(universe), tuple(marks))


def refusal_and_queue_checks(common, mode):
    w = common.window("2020-03-31", "H", mode)
    calendar = common.sessions
    without_due = replace(calendar, by_sale={d: r for d, r in calendar.by_sale.items() if d != w.execution})
    state = ledger.initial(w.model, w.signal, mode, "100000", {TEST_STOCK: 1})
    snap = ledger.snapshot(state)
    opens = w.execution
    order, fill = sample_order(w, TEST_STOCK, -1, 0, held=1, close="99")
    rejected = seal_files(w, [order], [fill])
    rejected_days = days(w, without_due, w.boundary, price_by_sid={TEST_STOCK: "99"})
    next_input = artificial_signal(common.windows[w.boundary], "99")
    no_sale = execute_window(w, without_due, snap, rejected, trusted(snap["sha256"], rejected), rejected_days,
                             next_signal=next_input)
    require(not no_sale.issues and not no_sale.checkpoint["queue"] and
            no_sale.checkpoint["positions"] == ((TEST_STOCK, 1),) and
            no_sale.next_decision.holdings[-1]["security_id"] == TEST_STOCK and
            no_sale.next_decision.holdings[-1]["held_shares"] == "1",
            "test", "rejected_sale_retained_exit", **w.key)
    out = [evidence("rejected_sale_keeps_exit", "synthetic", w, no_sale, snap["sha256"])]

    sale_order, sale_fill = sample_order(w, TEST_STOCK, -1, -1, held=1)
    sold = seal_files(w, [sale_order], [sale_fill])
    valid_days = days(w, without_due, opens, price_by_sid={TEST_STOCK: "100"})
    missing_due = execute_window(w, without_due, snap, sold, trusted(snap["sha256"], sold), valid_days, through=opens)
    require(len(missing_due.issues) == 1 and missing_due.issues[0]["status"] == "UNKNOWN" and
            missing_due.checkpoint["queue"][0]["due"] is None and missing_due.daily[-1].unsettled == ledger.money("99.97")
            and missing_due.daily[-1].settled == 100000 and not missing_due.checkpoint["positions"],
            "test", "missing_due_is_not_absent_sale", **w.key)
    out.append(evidence("sale_without_proved_settlement", "synthetic", w, missing_due, snap["sha256"]))
    empty = seal_files(w, [], [])
    daily = days(w, without_due, opens, price_by_sid={TEST_STOCK: "99"})
    full_trust = trusted(snap["sha256"], sold)
    tests = (
        ("missing_fill", replace(sold, fills=empty.fills), full_trust, "UNKNOWN", "missing_fill"),
        ("substituted_fill_same_count", replace(
            sold, fills=encode_csv(FILL_FIELDS, [{**sale_fill, "security_id": "TEST.SUBSTITUTE"}])),
         full_trust, "STOP", "unexpected_fill_key"),
        ("substituted_order_same_count", replace(
            sold, orders=encode_csv(packets.FIELDS, [{**sale_order, "security_id": "TEST.SUBSTITUTE"}])),
         full_trust, "STOP", "orders_sha256_mismatch"),
        ("substituted_packet", replace(
            sold, packets=empty.packets, orders=empty.orders), full_trust, "STOP", "packets_sha256_mismatch"),
    )
    for label, files, digest, status, reason in tests:
        why = expect(status, reason, execute_window, w, without_due, snap, files, digest, daily, through=opens)
        out.append(evidence(label, "synthetic", w, None, snap["sha256"], why))
    return out


def old_right_and_modes(common):
    calendar = common.sessions
    output = []
    observed = {}
    for mode in ledger.MODES:
        w = common.window("2020-03-31", "H", mode)
        due = calendar.rule(w.execution)
        payment = calendar.next_open(w.execution)
        opened = ledger.Right(TEST_STOCK, "2020-03-30", payment, ledger.money("2.50"))
        state = replace(ledger.initial(w.model, w.signal, mode, "100000", {TEST_STOCK: 1}), rights=(opened,))
        snap = ledger.snapshot(state)
        order, fill = sample_order(w, TEST_STOCK, -1, -1, held=1)
        files = seal_files(w, [order], [fill])
        event = ledger.Event(w.model, payment, TEST_STOCK, ledger.PAYMENT, opened.origin, opened.amount)
        feed = days(w, calendar, due.after, price_by_sid={TEST_STOCK: "100"}, events={payment: (event,)})
        cut = execute_window(w, calendar, json.loads(json.dumps(snap)), files, trusted(snap["sha256"], files),
                             feed, through=due.after)
        by_date = {d.date: d for d in cut.daily}
        require(not cut.issues and by_date[w.execution].rights == opened.amount and
                by_date[payment].rights == 0 and by_date[payment].settled == 100000 + opened.amount and
                all(x.nav == ledger.money("100102.47") for x in cut.daily) and not cut.checkpoint["positions"] and
                not cut.checkpoint["queue"] and not cut.checkpoint["rights"] and
                cut.checkpoint["paid_rights"] == ((TEST_STOCK, opened.origin),), "test", "old_right_payment", **w.key)
        observed[mode] = by_date[due.on]
        output.append(evidence("old_right_paid_after_sale", "synthetic", w, cut, snap["sha256"]))
        at_open = observed[mode]
        output.append(dict(case="first_open_within_two_modes", kind="synthetic", mode=mode, **w.key,
                           boundary=w.boundary, through=at_open.date, status="PASS",
                           cash_usd=at_open.settled, pending_usd=at_open.unsettled, rights_usd=at_open.rights,
                           equity_usd=at_open.equity, nav_usd=at_open.nav, from_snapshot_sha256=snap["sha256"]))
    a, b = (observed[m] for m in ledger.MODES)
    require(a.settled - b.settled == b.unsettled - a.unsettled == ledger.money("99.97") and
            a.nav == b.nav, "test", "two_settlement_modes")
    return output


def terminal_case(common, conditions, mode):
    w = common.window("2020-11-30", "M", mode)
    matches = [r for r in conditions if (r["signal"], r["date"], r["security_id"]) ==
               (w.signal, "2020-12-14", MRK)]
    require(len(matches) == 1 and (matches[0]["candidate_usd"], matches[0]["planned"]) == ("0.65", "2021-01-08"),
            "test", "late_mrk_terms")
    sample = matches[0]
    state = ledger.initial(w.model, w.signal, mode, "100000", {MRK: 1})
    snap = ledger.snapshot(state)
    event = ledger.Event(w.model, sample["date"], MRK, ledger.ENTITLEMENT, sample["date"],
                         ledger.money(sample["candidate_usd"]), sample["planned"], ledger.money(sample["candidate_usd"]))
    files = seal_files(w, [], [])
    result = execute_window(w, common.sessions, snap, files, trusted(snap["sha256"], files),
                            days(w, common.sessions, w.boundary, price_by_sid={MRK: "50"},
                                 events={event.date: (event,)}))
    require(len(result.daily) == 1 and result.sessions_processed == 21 and result.daily[0].date == w.boundary and
            result.daily[0].rights == ledger.money("0.65") and result.daily[0].settled == 100000 and
            result.checkpoint["rights"][0]["planned"] == "2021-01-08" and result.next_decision is None and
            not result.issues, "test", "terminal_account_or_late_mrk", **w.key)
    return evidence("terminal_late_mrk_right", "synthetic", w, result, snap["sha256"])


def artificial_checks(common, conditions):
    output = []
    for mode in ledger.MODES:
        for signal in sorted(set(common.windows) - {START, JAN}):
            w = common.window(signal, "H", mode)
            snap = ledger.snapshot(ledger.initial(w.model, w.signal, mode, "100000", {}))
            files = seal_files(w, [], [])
            result = execute_window(w, common.sessions, snap, files, trusted(snap["sha256"], files),
                                    days(w, common.sessions, w.execution), through=w.execution)
            require(result.daily[0].nav == 100000 and not result.checkpoint["queue"] and not result.issues and
                    result.next_decision is None, "test", "declared_zero_package", **w.key)
            output.append(evidence("declared_empty_package", "synthetic", w, result, snap["sha256"]))
        output.extend(refusal_and_queue_checks(common, mode))
        output.append(terminal_case(common, conditions, mode))
    output.extend(old_right_and_modes(common))
    return output
