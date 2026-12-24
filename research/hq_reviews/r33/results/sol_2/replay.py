"""Проверка счета и перенос к сигналу 28.02"""

from dataclasses import dataclass, field
import json

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest
from research.hq_reviews.r30.results.sol_2.replay import check_handoff
from research.hq_reviews.r31.results.sol_2.replay import require

from . import carry, fixtures, pinned
from .pinned import FIRST, LAST, SIGNAL


@dataclass
class Report:
    daily: list = field(default_factory=list)
    next: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    refused: list = field(default_factory=list)
    states: dict = field(default_factory=dict)
    event_counts: dict = field(default_factory=dict)


def dates_of(rows, field):
    return "|".join(sorted({getattr(row, field) for row in rows if getattr(row, field) is not None}))


def daily_row(slot, value, pair, pin, state, document, *, before=None, previous=None, result=None, old=None):
    day = value.date
    released = [s for s in old.queue if s.release == day] if old else []
    sales_due = [s for s in old.queue if s.due == day] if old else []
    ordinary = [e for e in result.events if e["type"] == ledger.ENTITLEMENT] if result else []
    payments = [e for e in result.events if e["type"] == ledger.PAYMENT] if result else []
    new = sum((ledger.money(e["amount_usd"]) for e in ordinary), ledger.ZERO)
    paid = sum((ledger.money(e["amount_usd"]) for e in payments), ledger.ZERO)
    proceeds = sum((s.net for s in released), ledger.ZERO)
    old_value = previous or value
    require(pin.account_sha256 == digest(pair.account) and pin.queue_sha256 == digest(pair.queue),
            "published_pair_sha", model=slot["model"], date=day)
    if result:
        require(state.positions == old.positions and not result.outcomes and state.applied_orders == old.applied_orders and
                state.queue == tuple(s for s in old.queue if s.release != day) and
                value.settled == old_value.settled + proceeds + paid and
                value.unsettled == old_value.unsettled - proceeds and value.rights == old_value.rights + new - paid and
                value.nav - old_value.nav == value.equity - old_value.equity + new,
                "holdings_or_cash_components_dont_reconcile", model=slot["model"], date=day)
    return dict(path=slot["path"], model=slot["model"], slot=slot["slot"], signal=slot["signal"], date=day,
                previous_date=before.date if before else "", status=result.status if result else "OPENING",
                scope="FIXED_HOLDINGS", authorization="NOT_GRANTED", mode=state.mode,
                account_before_sha256=before.account_sha256 if before else "",
                queue_before_sha256=before.queue_sha256 if before else "",
                account_sha256=pin.account_sha256, queue_sha256=pin.queue_sha256,
                snapshot_sha256=decode(pair.account)["sha256"], day_sha256=result.day_sha256 if result else "",
                source_day_sha256=document.record["source_sha256"], prices_day_sha256=document.record["prices_sha256"],
                carried_terms=result.carried_terms if result else 0, session_terms=result.session_terms if result else 0,
                held_securities=len(state.positions), equity_usd=ledger.text(value.equity), cash_model_usd=ledger.text(value.settled),
                pending_sales_usd=ledger.text(value.unsettled), open_rights_usd=ledger.text(value.rights),
                nav_usd=ledger.text(value.nav), nav_change_usd=ledger.text(value.nav-old_value.nav),
                new_rights_usd=ledger.text(new), cash_payments_usd=ledger.text(paid), released_sales_usd=ledger.text(proceeds),
                new_events=len(ordinary), payment_events=len(payments), released_sales=len(released),
                sales_due_on_day=dates_of(sales_due, "due"), sales_due_dates=dates_of(state.queue, "due"),
                sale_release_dates=dates_of(released, "release"), pending_sale_release_dates=dates_of(state.queue, "release"),
                open_right_payment_dates=dates_of(state.rights, "planned"),
                paid_origins="|".join(e["security_id"] + "/" + e["origin"] for e in sorted(
                    payments, key=lambda e: (e["security_id"], e["origin"]))))


def next_row(bridge, slot, result):
    handoff = result.handoff
    snapshot = decode(result.snapshots.account)
    check_handoff(bridge, slot, handoff, snapshot)
    following = bridge.signals["nominal", slot["model"], LAST]
    contents = json.loads(handoff.inventory)
    require(result.through == LAST and following["slot"] == str(int(slot["slot"]) + 3) and
            contents["signal"] == LAST and contents["model"] == slot["model"] and
            contents["hashes"]["forecast.json"] == following["forecast_sha256"] and
            all(row["signal"] == LAST for row in handoff.decision.marks),
            "next_signal_context_or_forecast", model=slot["model"], date=LAST)
    return dict(path=slot["path"], model=slot["model"], previous_slot=slot["slot"], next_slot=following["slot"],
                date=LAST, mode="OWN", authorization="NOT_GRANTED",
                account_sha256=result.pin.account_sha256, snapshot_sha256=handoff.previous["snapshot_sha256"],
                queue_sha256=result.pin.queue_sha256, inventory_sha256=handoff.previous["inventory_sha256"],
                forecast_sha256=following["forecast_sha256"], open_rights=len(snapshot["rights"]),
                nav_usd=ledger.text(result.valuation.nav))


def run_fixed(root, spec, days, pairs, report):
    bridge = spec.bridge
    for model in pinned.SLOTS:
        slot = bridge.signals["nominal", model, SIGNAL]
        window = bridge.grid.window(SIGNAL, model, bridge.mode)
        pair, pin = pairs[model]
        initial = ledger.restore(decode(pair.account), bridge.calendar)
        first = days[FIRST]
        marks = carry.prices(window, slot["path"], FIRST, first.prices, first.record["prices_sha256"], first.record)
        value = ledger.measure(initial, marks.marks)
        control = spec.opening[model,]
        require(value.nav == ledger.money(control["nav_usd"]) and len(initial.rights) == int(control["rights"]),
                "opening_nav_or_rights_mismatch", model=model, date=FIRST)
        report.daily.append(daily_row(slot, value, pair, pin, initial, first))
        report.states[model, FIRST] = pair, pin
        ordinary, payments = 0, 0
        for date, document in days.items():
            if date == FIRST:
                continue
            result = carry.advance(root, slot, date, pair, pin, **fixtures.arguments(document))
            if not result.committed:
                report.refused.append(dict(model=model, date=date, through=result.through, status=result.status))
                report.issues.extend(dict(row, case="fixed_holdings") for row in result.issues)
                break
            cash = ledger.restore(decode(result.snapshots.account), bridge.calendar)
            row = daily_row(slot, result.valuation, result.snapshots, result.pin, cash, document,
                            before=pin, previous=value, result=result, old=initial)
            report.daily.append(row)
            ordinary += row["new_events"]
            payments += row["payment_events"]
            pair, pin, initial, value = result.snapshots, result.pin, cash, result.valuation
            report.states[model, date] = pair, pin
            if result.handoff:
                report.next.append(next_row(bridge, slot, result))
        report.event_counts[model] = ordinary, payments


def verify(report):
    require(len(report.daily) == 57 and len(report.next) == 3 and not report.refused,
            "fixed_holdings_coverage")
    for m in pinned.SLOTS:
        values = [r for r in report.daily if r["model"] == m]
        due, = [r for r in values if r["sales_due_on_day"]]
        release, = [r for r in values if r["released_sales"]]
        require(len(values) == 19 and values[0]["date"] == FIRST and values[-1]["date"] == LAST and
                due["date"] == "2020-02-05" and due["released_sales"] == 0 and
                release["date"] == "2020-02-06" and release["pending_sales_usd"] == "0" and
                release["released_sales_usd"] == values[0]["pending_sales_usd"] and
                report.event_counts[m] == (7, 3) and values[-1]["new_events"] == 1 and
                "2020-03-01" in values[-1]["open_right_payment_dates"].split("|"),
                "fixed_portfolio_event_or_settlement_coverage", model=m)
