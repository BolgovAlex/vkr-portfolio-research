"""Изолированные окна и подмены входов без нового исполнения"""

from dataclasses import replace
from hashlib import sha256
import json

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import inputs, window as r27

from .assembly import TERM_FIELDS, EventDay, assemble_window
from .verification import SETTLEMENTS, next_input, record, require


OLD_SID = "TEST.PREVIOUS_RIGHT"


def quote_fixture(window, values, log, *, late_from=None, late_value=None):
    def quote(date, sid):
        log.append((date, sid))
        value = late_value if late_from and date > late_from else values[sid]
        return dict(signal=window.signal, date=date, security_id=sid, status="OK",
                    value_usd=value, source_status="SYNTHETIC", reason="")
    return quote


def empty_feed(w, date):
    return EventDay(w.model, w.signal, date, (), (), (), True)


def old_right_feed(w, date, right, rate, offered=None):
    if date != right.planned:
        return empty_feed(w, date)
    payment = dict(model=w.model, date=date, security_id=right.security_id,
                   type=ledger.PAYMENT, origin=right.origin, amount_usd=ledger.text(right.amount))
    term = {k:v for k,v in payment.items() if k != "amount_usd"}
    return EventDay(w.model, w.signal, date, (payment,), ({**term,"planned":date,
                    "per_share":rate if offered is None else offered},), (), True)


def anchor(w, right, rate):
    return r27.encode_csv(TERM_FIELDS, [dict(
        model=w.model, date=right.origin, security_id=right.security_id, type=ledger.ENTITLEMENT,
        origin=right.origin, planned=right.planned, per_share=rate,
    )])


def invoke(w, calendar, state, rates, quote, events, **kwargs):
    snap = ledger.snapshot(state)
    files = inputs.seal_files(w, [], [])
    trust = inputs.trusted(snap["sha256"], files)
    result = assemble_window(w, calendar, json.loads(json.dumps(snap)), files, trust,
                             quote=quote, event_day=events, origin_tape=rates,
                             origin_sha256=sha256(rates).hexdigest(), **kwargs)
    return result, trust.snapshot


def past_calendar(root, common):
    past = "2020-02-27"
    matches = [r for r in inputs.table(root, SETTLEMENTS) if r["sale_date"] == past]
    require(len(matches) == 1, "synthetic_calendar", "prior_sale_settlement")
    row = matches[0]
    due = ledger.Settlement(row["settlement_t_plus_2"], row["first_open_on_or_after"],
                            row["first_open_strictly_after"])
    require((due.due,due.on,due.after) == ("2020-03-02","2020-03-02","2020-03-03"),
            "synthetic_calendar", "prior_sale_release_dates")
    return replace(common.sessions, by_sale={**common.sessions.by_sale, past:due})


def own_nonempty(root, common, hashes):
    calendar = past_calendar(root, common)
    rows, faults = [], []
    for mode in ledger.MODES:
        w = common.window("2020-02-28", "H", mode)
        right = ledger.Right(OLD_SID,"2020-02-25","2020-03-04",ledger.money("1.23"))
        sell_day, sell_signal = "2020-02-27", "2020-02-26"
        due = calendar.rule(sell_day)
        sale = ledger.Sale(OLD_SID,sell_signal,sell_day,due.due,due.opening(mode),ledger.money("99.97"))
        opening = replace(ledger.initial(w.model,w.signal,mode,"100000",{inputs.FE:7}),
                          queue=(sale,), rights=(right,), applied_orders=((sell_signal,OLD_SID),))
        pin = anchor(w,right,"1.23")
        mark = next(r["mark_usd"] for r in common.marks[w.boundary] if r["security_id"] == inputs.FE)
        quotes = {inputs.FE:mark}
        events = lambda date: old_right_feed(w,date,right,"1.23")
        counts = []
        completed, start_sha = invoke(
            w,calendar,opening,pin,quote_fixture(w,quotes,counts),events,
            next_signal=next_input(common,hashes,w.model,w.boundary)
        )
        held = {r["security_id"]:r["held_shares"] for r in completed.handoff.decision.holdings} if completed.handoff else {}
        require(completed.status == "PASS" and completed.handoff is not None and
                held.get(inputs.FE) == "7" and completed.checkpoint["positions"] == ((inputs.FE,7),) and
                not completed.checkpoint["queue"] and not completed.checkpoint["rights"] and
                completed.checkpoint["paid_rights"] == ((OLD_SID,right.origin),) and
                completed.last_valuation.settled == ledger.money("100101.20"), "synthetic", "carry_account")
        by_date = {d.date:d for d in completed.daily}
        require(by_date[due.due].settled == (ledger.money("100099.97") if mode == ledger.ON else ledger.money("100000"))
                and by_date[due.after].unsettled == 0 and
                all(x.nav == by_date[due.due].nav for x in completed.daily),
                "synthetic", "settlement_or_double_count")
        rows.append(record("nonempty_carry","synthetic",w,completed,start_sha,0,w.boundary))

        bad, _ = invoke(w,calendar,opening,pin,quote_fixture(w,quotes,[]),
                        lambda d: old_right_feed(w,d,right,"1.23","1.24"),through=right.planned)
        require(bad.status == "STOP" and bad.checkpoint is None and bad.handoff is None and
                bad.last_valuation.date == "2020-03-03" and len(bad.issues) == 1 and
                bad.issues[0]["reason"] == "rate_or_date_differs_from_origin" and
                bad.issues[0]["type"] == ledger.PAYMENT, "synthetic", "same_amount_changed_rate")
        rows.append(record("payment_rate_substitution","synthetic",w,bad,start_sha,0,right.planned))
        faults.extend(dict(scope="synthetic_expected",**r) for r in bad.issues)

        cutoff = "2020-03-03"
        before, after = [], []
        first, _ = invoke(w,calendar,opening,pin,quote_fixture(w,quotes,before),events,through=cutoff)
        second, _ = invoke(w,calendar,opening,pin,quote_fixture(w,quotes,after,late_from=cutoff,late_value="1"),events,
                           through=cutoff)
        require(first == second and before == after and len(before) == 2 and max(d for d,_ in before) == cutoff and
                first.status == "PASS" and first.handoff is None, "synthetic", "future_quote_affects_prefix")
        rows.append(record("late_price_outside_prefix","synthetic",w,first,start_sha,0,cutoff))
    return rows, faults


def two_obstacles(common, conditions):
    mode = ledger.ON
    w = common.window("2020-05-29","B",mode)
    day = "2020-06-12"
    raw = [r for r in conditions if (r["signal"],r["date"],r["event"]) == (w.signal,day,"STOP")]
    ids = {x["security_id"] for x in raw}
    require(len(raw) == len(ids) == 2, "synthetic", "simultaneous_sources")
    start = ledger.initial(w.model,w.signal,mode,"100000",{sid:1 for sid in ids})
    values = {sid:"100" for sid in ids}
    visited, events_seen = [], []
    blockers = tuple(dict(model=w.model,signal=w.signal,date=day,security_id=r["security_id"],
                          type=ledger.ENTITLEMENT,origin=day,source_status=r["event"],action_status="STOP",
                          action="accrual",reason=r["cause"]) for r in sorted(raw,key=lambda v:v["security_id"]))

    def events(date):
        events_seen.append(date)
        return EventDay(w.model,w.signal,date,(),(),blockers if date==day else (),True)

    outcome, start_sha = invoke(
        w,common.sessions,start,r27.encode_csv(TERM_FIELDS,[]),quote_fixture(w,values,visited),events,through=w.boundary
    )
    require(outcome.status == "STOP" and len(outcome.issues) == 2 and
            {e["security_id"] for e in outcome.issues} == ids and
            {e["date"] for e in outcome.issues} == {day} and outcome.last_valuation.date == "2020-06-11" and
            outcome.last_valuation.nav == 100200 and max(events_seen) == max(d for d,_ in visited) == day and
            outcome.checkpoint is None and outcome.checkpoint_sha256 is None and outcome.handoff is None,
            "synthetic", "same_day_blockers_or_invalid_checkpoint")
    return record("two_same_day_obstacles","synthetic",w,outcome,start_sha,0,day), [
        dict(scope="synthetic_expected",**r) for r in outcome.issues
    ]


def terminal(common):
    w = common.window("2020-11-30","M",ledger.AFTER)
    result, start = invoke(w,common.sessions,ledger.initial(w.model,w.signal,w.mode,"100000",{}),
                           r27.encode_csv(TERM_FIELDS,[]),quote_fixture(w,{},[]),lambda date: empty_feed(w,date))
    require(result.status == "PASS" and result.handoff is None and len(result.daily) == 1 and
            result.last_valuation.date == w.boundary and result.last_valuation.nav == 100000 and
            result.checkpoint_sha256 is not None, "synthetic", "terminal_not_a_new_signal")
    return record("terminal_account","synthetic",w,result,start,0,w.boundary)
