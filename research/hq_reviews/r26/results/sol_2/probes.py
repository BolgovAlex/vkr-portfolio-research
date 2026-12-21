"""Искусственные книги для двух режимов расчетов"""

import json
from hashlib import sha256

from month_ledger import (
    AFTER, ENTITLEMENT, MODES, ON, PAYMENT, RATE, Event, LedgerError, Session, Trade,
    advance, initial, money, restore, snapshot,
)


SYNTHETIC_FIELDS = ("case", "mode", "date", "status", "cash_usd", "pending_usd", "rights_usd",
                    "equity_usd", "nav_usd", "reason")


def frozen(state):
    return json.dumps(snapshot(state), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def signature(state):
    return sha256(frozen(state).encode()).hexdigest()


def trade(signal, date, sid, shares, price="100", *, model="H"):
    px = money(price)
    return Trade(model, signal, date, sid, shares, shares, px, abs(shares) * px * RATE, px)


def event(day, sid, origin, amount, planned=None, per_share=None):
    kind = PAYMENT if planned is None else ENTITLEMENT
    return Event("H", day, sid, kind, origin, money(amount),
                 planned, money(per_share) if per_share is not None else None)


def session(day, *, fills=(), events=(), closes=None, off=(), certified=True):
    return Session(day, tuple(fills), tuple(events), {} if closes is None else closes, certified, tuple(off))


def expected_error(code, reason, fn, *args):
    try:
        fn(*args)
    except LedgerError as exc:
        assert (exc.issue["status"], exc.issue["reason"]) == (code, reason), exc.issue
        return exc.issue
    raise AssertionError(f"expected {code} {reason}")


def record(label, result, status="PASS", reason=""):
    d = result.valuation
    return dict(zip(SYNTHETIC_FIELDS, (label, result.state.mode, d.date, status, d.settled,
                                      d.unsettled, d.rights, d.equity, d.nav, reason)))


def stopped(label, mode, d, detail):
    return dict(zip(SYNTHETIC_FIELDS, (label, mode, d, detail["status"], "", "", "", "", "", detail["reason"])))


def month_edge(calendar, mode):
    first, signal, sale, feb3, feb4, feb5 = ("2020-01-29", "2020-01-30", "2020-01-31",
                                           "2020-02-03", "2020-02-04", "2020-02-05")
    book = initial("H", first, mode, "0", {"TEST_A": 3})
    right = event(signal, "TEST_A", signal, "1.5", feb5, "0.5")
    start = advance(book, calendar, session(signal, events=(right,), closes={"TEST_A": money(100)}))
    closing = advance(start.state, calendar, session(sale, fills=(trade(signal, sale, "TEST_A", -3),)))
    assert not closing.state.positions and len(closing.state.rights) == len(closing.state.queue) == 1
    assert closing.state.queue[0].due == feb4
    assert (closing.valuation.settled, closing.valuation.unsettled, closing.valuation.rights) == (
        0, money("299.91"), money("1.5"))
    purchase = session(feb3, fills=(trade(sale, feb3, "TEST_B", 1, "1"),), closes={"TEST_B": money(1)})
    old_snapshot = frozen(closing.state)
    too_soon = expected_error("STOP", "insufficient_cash_before_payments", advance, closing.state, calendar, purchase)
    weekend = expected_error("STOP", "nonconsecutive_or_replayed_session", advance, closing.state, calendar,
                             session("2020-02-01"))
    assert frozen(closing.state) == old_snapshot
    replayed = restore(json.loads(old_snapshot), calendar)
    continued = []
    previous = closing.state
    for d, events in ((feb3, ()), (feb4, ()), (feb5, (event(feb5, "TEST_A", signal, "1.5"),))):
        next_input = session(d, events=events)
        a = advance(previous, calendar, next_input)
        b = advance(replayed, calendar, next_input)
        assert a == b and a.valuation.nav == money("301.41")
        previous, replayed = a.state, b.state
        continued.append(a)
    assert continued[0].valuation.settled == 0
    assert continued[1].valuation.settled == (money("299.91") if mode == ON else 0)
    assert continued[-1].valuation.settled == money("301.41")
    assert not continued[-1].state.rights and not continued[-1].state.queue
    duplicate = expected_error("STOP", "right_already_paid", advance, previous, calendar,
                               session("2020-02-06", events=(event("2020-02-06", "TEST_A", signal, "1.5"),)))
    return [
        record("month_end_sale_with_old_right", closing),
        stopped("buy_from_future_sale_receipt", mode, feb3, too_soon),
        stopped("weekend_not_a_trading_open", mode, "2020-02-01", weekend),
        *(record("continuous_equals_resumed", r) for r in continued),
        stopped("replayed_payment", mode, "2020-02-06", duplicate),
    ]


def october(calendar, mode):
    d6, d7, d8, d9, d12, d13, d14 = (f"2020-10-{d:02}" for d in (6, 7, 8, 9, 12, 13, 14))
    assert (calendar.rule(d7).due, calendar.rule(d8).due) == (d9, d13)
    current = initial("H", d6, mode, "0", {"TEST_A": 1, "TEST_B": 1})
    days = (
        session(d7, fills=(trade(d6, d7, "TEST_A", -1),), closes={"TEST_B": money(100)}),
        session(d8, fills=(trade(d7, d8, "TEST_B", -1),)),
        session(d9), session(d12), session(d13), session(d14),
    )
    out = []
    expected = [0, 0, "99.97", "99.97", "199.94", "199.94"] if mode == ON else [0, 0, 0, "99.97", "99.97", "199.94"]
    for i, current_day in enumerate(days):
        result = advance(current, calendar, current_day)
        assert result.valuation.settled == money(expected[i])
        if i >= 1:
            assert result.valuation.nav == money("199.94")
        current = result.state
        out.append(record("october_settlement_and_trading", result))
    return out


def missing_settlement(calendar, mode):
    start, sale, last = "2020-12-28", "2020-12-29", "2020-12-30"
    account = initial("H", start, mode, "0", {"TEST_A": 1})
    first = advance(account, calendar, session(sale, fills=(trade(start, sale, "TEST_A", -1),)))
    assert len(first.issues) == 1 and first.issues[0]["status"] == "UNKNOWN"
    second = advance(restore(json.loads(frozen(first.state)), calendar), calendar, session(last))
    assert first.state.queue[0].due is None and second.state.queue == first.state.queue
    assert second.valuation.settled == 0 and second.valuation.nav == money("99.97")
    return [record("missing_settlement_date", first, "UNKNOWN", first.issues[0]["reason"]),
            record("cash_stays_queued_at_horizon", second, "UNKNOWN", first.issues[0]["reason"])]


def payment_gates(calendar, mode):
    start, origin, current, monday = "2020-01-29", "2020-01-30", "2020-01-31", "2020-02-03"
    book = initial("H", start, mode, "0", {"TEST_A": 1})
    today = event(origin, "TEST_A", origin, "100", current, "100")
    p = advance(book, calendar, session(origin, events=(today,), closes={"TEST_A": money(100)})).state
    purchase = (trade(origin, current, "TEST_B", 1),)
    receipt = event(current, "TEST_A", origin, "100")
    denied = expected_error("STOP", "insufficient_cash_before_payments", advance, p, calendar, session(
        current, fills=purchase, events=(receipt,), closes={"TEST_A": money(100), "TEST_B": money(100)}
    ))
    successful = advance(p, calendar, session(current, events=(receipt,), closes={"TEST_A": money(100)}))
    assert successful.valuation.settled == 100
    sunday = "2020-02-02"
    off = event(origin, "TEST_A", origin, "100", sunday, "100")
    start_off = advance(book, calendar, session(origin, events=(off,), closes={"TEST_A": money(100)}))
    before = advance(start_off.state, calendar, session(current, closes={"TEST_A": money(100)}))
    ambiguous = expected_error("UNKNOWN", "unproved_due_payment", advance, before.state, calendar,
                               session(monday, closes={"TEST_A": money(100)}))
    confirmed = advance(before.state, calendar, session(
        monday, off=(event(sunday, "TEST_A", origin, "100"),), closes={"TEST_A": money(100)}
    ))
    assert confirmed.valuation.nav == before.valuation.nav and confirmed.valuation.settled == 100
    return [
        stopped("buy_from_same_day_dividend", mode, current, denied),
        record("explicit_dividend_after_buys", successful),
        stopped("unproved_weekend_dividend", mode, monday, ambiguous),
        record("proved_weekend_dividend", confirmed),
    ]


def synthetic(calendar):
    return [
        row for mode in MODES
        for test in (month_edge, october, missing_settlement, payment_gates)
        for row in test(calendar, mode)
    ]
