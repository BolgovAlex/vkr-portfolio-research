"""Сквозные контроли S48 на искусственных свидетельствах в формате загрузки."""

from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .engine import Evidence, action_state, summarize_window
from .provenance import TABLES, claims, named


WIDTH = 200
ACCOUNT = "fixture-account"
SIGNAL = "2025-11-28"
NEXT_SIGNAL = "2025-12-31"
ENTRY = "2025-12-01"
SHARED = "2026-01-02"
TERMINAL = "2026-02-02"
ISSUES = tuple(f"fixture-{number:03d}" for number in range(1, WIDTH + 1))
FIXTURE_POSITIONS = ISSUES
TARGET = ISSUES[0]
EVENT = "fixture-corporate-action"
SHARED_ORDER = "fixture-shared-order"
DEFERRED_ORDER = "fixture-deferred-order"


def reference(kind, *key):
    return "synthetic://" + "/".join((kind, *key))


def sessions(first, last):
    closed = {"2025-12-25", "2026-01-01", "2026-01-19"}
    day, end = date.fromisoformat(first), date.fromisoformat(last)
    result = []
    while day <= end:
        token = day.isoformat()
        if day.weekday() < 5 and token not in closed:
            result.append(token)
        day += timedelta(days=1)
    return result


def market(signal, issue, session):
    return {
        "signal": signal, "issue": issue, "session": session, "listing": "dated",
        "print_ref": reference("venue-print", issue, session), "trade_status": "not_halted",
        "correction_chain": "confirmed", "source": reference("venue-feed", session),
        "venue": "FIXTURE", "print_at": session + "T16:00:00-05:00", "price": "100.00", "size": 20,
        "listing_ref": reference("listing", issue, session),
        "status_ref": reference("trading-status", issue, session), "status_at": session + "T15:59:59-05:00",
        "correction_ref": reference("corrections", issue, session),
    }


def order(order_id, issue, day, side, settlement, first_open):
    return {
        "account": ACCOUNT, "order_id": order_id, "issue": issue, "session": day, "side": side,
        "registration_ref": reference("registration", order_id), "admissibility": "approved",
        "admissibility_ref": reference("admissibility", order_id), "outcome": "filled",
        "outcome_ref": reference("fill", order_id), "lots": 2, "filled_lots": 2,
        "decision_at": day + "T15:45:00-05:00", "registered_at": day + "T15:50:00-05:00",
        "outcome_at": day + "T16:00:00-05:00",
        "settled_at": settlement + "T17:00:00-05:00", "settlement_ref": reference("settlement", order_id),
        "available_at": first_open + "T09:30:00-05:00", "availability_ref": reference("available", order_id),
    }


def plan(issue, day, *order_ids):
    return {
        "account": ACCOUNT, "issue": issue, "session": day,
        "coverage_ref": reference("order-plan", ACCOUNT, issue, day),
        "kind": "registered" if order_ids else "none", "order_ids": list(order_ids),
    }


def fixture():
    windows = [
        {"signal": SIGNAL, "sessions": sessions(ENTRY, SHARED), "issues": ISSUES,
         "closing_at": SHARED + "T16:00:00-05:00"},
        {"signal": NEXT_SIGNAL, "sessions": sessions(SHARED, TERMINAL), "issues": ISSUES,
         "terminal": True, "closing_at": TERMINAL + "T16:00:00-05:00"},
    ]
    prices = [
        {"signal": window["signal"], "issue": issue, "session": day, "price": "cta_primary_raw",
         "identity": "dated", "source": reference("daily-mark", issue, day), "venue": "FIXTURE",
         "close": "100.00", "mark_ref": reference("daily-mark", issue, day),
         "identity_ref": reference("dated-identity", issue, day)}
        for window in windows for issue in ISSUES for day in window["sessions"]
    ]
    markets = [market(signal, issue, day) for signal, day in ((SIGNAL, ENTRY), (SIGNAL, SHARED), (NEXT_SIGNAL, SHARED))
               for issue in ISSUES]
    books = [
        {"signal": signal, "account": ACCOUNT, "active_issues": FIXTURE_POSITIONS, "pending_order_ids": [],
         "opened_at": signal + "T18:00:00-05:00",
         "closed_at": (SHARED if signal == SIGNAL else TERMINAL) + "T16:00:00-05:00",
         "opening_ref": reference("opening-book", signal), "closing_ref": reference("closing-book", signal),
         "pending_ref": reference("pending-registry", signal),
         "reconciliation_ref": reference("book-reconciliation", signal),
         "active_positions_ref": reference("active-positions", signal)}
        for signal in (SIGNAL, NEXT_SIGNAL)
    ]
    coverage = [
        {"signal": signal, "issue": issue, "account": ACCOUNT,
         "complete_ref": reference("corporate-coverage", signal, issue),
         "from": ENTRY if signal == SIGNAL else SHARED, "through": SHARED if signal == SIGNAL else TERMINAL}
        for signal in (SIGNAL, NEXT_SIGNAL) for issue in ISSUES
    ]
    orders = [order(f"entry-{issue}", issue, ENTRY, "buy", "2025-12-02", "2025-12-03") for issue in ISSUES]
    orders.append(order(SHARED_ORDER, TARGET, SHARED, "sell", "2026-01-05", "2026-01-06"))
    plans = [plan(issue, ENTRY, f"entry-{issue}") for issue in ISSUES]
    plans.extend(plan(issue, SHARED, SHARED_ORDER) if issue == TARGET else plan(issue, SHARED) for issue in ISSUES)
    return bind_primary({
        "windows": windows, "prices": prices, "markets": markets, "books": books, "coverage": coverage,
        "orders": orders, "order_plans": plans,
        "settlements": [
            {"session": ENTRY, "settlement": "2025-12-02", "first_open": "2025-12-03", "lag": 1},
            {"session": SHARED, "settlement": "2026-01-05", "first_open": "2026-01-06", "lag": 1},
            {"session": TERMINAL, "settlement": "2026-02-03", "first_open": "2026-02-04", "lag": 1},
        ],
        "events": [
            {"event_id": EVENT, "issue": TARGET, "kind": "merger", "effective": "2025-12-10",
             "scheduled_pay": "2025-12-11", "needs_cash": True, "needs_stock": True,
             "source": reference("issuer-terms", EVENT), "terms_ref": reference("issuer-terms", EVENT)},
        ],
        "links": [{"signal": SIGNAL, "issue": TARGET, "event_ids": [EVENT]}],
        "actions": [
            {"account": ACCOUNT, "event_id": EVENT, "right": "entitled", "right_ref": reference("right", EVENT), "earned_at": "2025-12-10T09:00:00-05:00",
             "delivered_at": "2025-12-11T09:30:00-05:00", "stock_delivery_ref": reference("delivery", EVENT),
             "posted_at": "2025-12-11T15:00:00-05:00", "posting_ref": reference("posting", EVENT),
             "available_at": "2025-12-12T09:30:00-05:00",
             "availability_ref": reference("cash-available", EVENT)},
        ],
    })


def bind_primary(data, *, known_events=None):
    """Подготовить отдельные синтетические записи известного происхождения."""
    events = (known_events or {}) | {event["event_id"]: event for event in data.get("events", [])}
    registry = {}
    for table in TABLES:
        for row in data.get(table, []):
            for field, kind, facts in claims(table, row, events):
                ref = row.get(field)
                if named(ref):
                    source = row["source"] if kind == "venue_trade" else reference("primary-export", kind)
                    record = {"ref": ref, "kind": kind, "source": source, "record_id": ref, "facts": facts}
                    assert ref not in registry or registry[ref] == record, ref
                    registry[ref] = record
    data["primary_records"] = list(registry.values())
    return data


def find(rows, **key):
    return next(row for row in rows if all(row.get(field) == value for field, value in key.items()))


def load_fixture(folder, case, payload):
    path = folder / f"{case}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return Evidence.from_json(path)


def replay(folder, case, payload):
    windows, evidence = load_fixture(folder, case, payload)
    return [summarize_window(window, evidence, width=WIDTH) for window in windows]


def checked_target(result, expected_width, expected_reasons, *, issue=TARGET):
    paths, summary = result
    reasons = sorted({reason for _, reason, _ in paths[issue][1]})
    assert summary["strict_paths"] == expected_width, (summary, reasons)
    assert reasons == sorted(expected_reasons), reasons
    return {"strict_paths": summary["strict_paths"], "reasons": reasons, "verdict": summary["verdict"]}


def mutation_checks(folder, baseline):
    changes = (
        ("registration", "orders", {"order_id": SHARED_ORDER}, {"registration_ref": ""},
         ("order_registration_unverified",)),
        ("outcome", "orders", {"order_id": SHARED_ORDER}, {"outcome_ref": ""},
         ("order_outcome_unverified",)),
        ("posting", "actions", {"event_id": EVENT}, {"posting_ref": ""},
         ("cash_posting_unverified", "cash_availability_unverified")),
        ("stock_delivery", "actions", {"event_id": EVENT}, {"stock_delivery_ref": ""},
         ("stock_delivery_unverified",)),
        ("availability_time", "actions", {"event_id": EVENT}, {"available_at": ""},
         ("cash_availability_unverified",)),
        ("unknown_date", "actions", {"event_id": EVENT}, {"posted_at": "unknown"},
         ("cash_posting_unverified", "cash_availability_unverified")),
        ("foreign_account", "actions", {"event_id": EVENT}, {"account": "fixture-foreign-account"},
         ("right_unverified", "stock_delivery_unverified", "cash_posting_unverified",
          "cash_availability_unverified")),
        ("crossstats_only", "markets", {"signal": SIGNAL, "issue": TARGET, "session": SHARED},
         {"print_ref": 1000, "crossstats": True, "crossstats_volume": 1000, "source": reference("crossstats", SHARED)},
         ("market_print_unverified",)),
        ("crossstats_volume_as_text", "markets", {"signal": SIGNAL, "issue": TARGET, "session": SHARED},
         {"print_ref": "258256", "crossstats": True, "source": "nasdaq_cross_volume:raw"},
         ("market_print_unverified",)),
        ("settled_before_trade", "orders", {"order_id": SHARED_ORDER},
         {"settled_at": "2025-12-31T17:00:00-05:00"},
         ("trade_settlement_chronology_invalid", "trade_settlement_unverified", "sale_cash_availability_unverified")),
        ("settled_before_standard_without_exception", "orders", {"order_id": SHARED_ORDER},
         {"settled_at": SHARED + "T17:00:00-05:00"},
         ("trade_settlement_chronology_invalid", "trade_settlement_unverified", "sale_cash_availability_unverified")),
        ("cash_before_next_exchange_open", "orders", {"order_id": SHARED_ORDER},
         {"settled_at": "2026-01-09T08:30:00-05:00", "available_at": "2026-01-10T10:00:00-05:00"},
         ("sale_cash_availability_unverified",)),
    )
    results = {}
    for case, table, selector, updates, reasons in changes:
        payload = deepcopy(baseline)
        find(payload[table], **selector).update(updates)
        first, _ = replay(folder, case, bind_primary(payload))
        results[case] = checked_target(first, WIDTH - 1, reasons)
        assert not first[1]["admitted"], first[1]
    return results


def post_close_cash(folder, baseline):
    payload = deepcopy(baseline)
    find(payload["actions"], event_id=EVENT)["available_at"] = SHARED + "T16:01:00-05:00"
    windows, evidence = load_fixture(folder, "cash_available_after_close", bind_primary(payload))
    first = windows[0]
    state, reasons = action_state(
        evidence.events[EVENT], evidence.actions[ACCOUNT, EVENT], first.sessions[-1], first.closing_at
    )
    assert state["cash_posting"] == "confirmed" and state["cash_availability"] == "confirmed_later"
    assert state["cash_by_exit"] == "not_available_at_exit" and not reasons, state
    _, summary = summarize_window(first, evidence, width=WIDTH)
    assert summary["admitted"] and summary["strict_paths"] == WIDTH
    return {"closing_at": first.closing_at, **state}


def separate_contingent_right(folder, baseline):
    payload = deepcopy(baseline)
    event = find(payload["events"], event_id=EVENT)
    event.update(kind="contingent_merger_right", needs_stock=False, contingent_payout=True)
    incomplete, _ = replay(folder, "fixed_payment_does_not_close_contingent_right", bind_primary(payload))
    pending = checked_target(incomplete, WIDTH - 1, ("contingent_disposition_unverified",))
    proof = find(payload["actions"], event_id=EVENT)
    proof.update(terminated_without_payment_ref=reference("contingent-finished", EVENT),
                 terminated_at="2025-12-29T12:00:00-05:00")
    terminated, _ = replay(folder, "contingent_right_separately_closed", bind_primary(payload))
    closed = checked_target(terminated, WIDTH, ())
    return {"fixed_payment_only": pending, "proved_termination": closed}


def order_outcomes(folder, baseline, first):
    reported = {
        "filled": find(first[0][TARGET][0], session=ENTRY)["order_outcome"],
        "not_scheduled": find(first[0][ISSUES[-1]][0], session=SHARED)["order_outcome"],
    }
    for outcome, fields in (
        ("unknown", {"outcome_ref": ""}),
        ("rejected", {"outcome": "rejected", "admissibility": "rejected", "filled_lots": 0,
                      "outcome_ref": reference("rejection", TARGET)}),
        ("partial", {"outcome": "partial", "filled_lots": 1,
                     "remainder_resolution_ref": reference("remainder-cancel", TARGET)}),
    ):
        payload = deepcopy(baseline)
        find(payload["orders"], order_id=f"entry-{TARGET}").update(fields)
        first, _ = replay(folder, outcome, bind_primary(payload))
        reported[outcome] = find(first[0][TARGET][0], session=ENTRY)["order_outcome"]
        assert first[1]["strict_paths"] == WIDTH - (outcome == "unknown"), first[1]
    assert len(set(reported.values())) == 5 and all(key == value for key, value in reported.items())
    return reported


def terminal_checks(folder, baseline, second):
    final_row = find(second[0][TARGET][0], session=TERMINAL)
    assert final_row["order_outcome"] == "not_scheduled" and final_row["market_print"] == "unverified"
    assert second[1]["account_complete"] and not second[1]["admitted"]
    assert second[1]["strict_paths"] == WIDTH and second[1]["verdict"] == "diagnostic_terminal_ready"

    payload = deepcopy(baseline)
    final = order(DEFERRED_ORDER, TARGET, TERMINAL, "sell", "2026-02-03", "2026-02-04")
    final.update({
        "origin_session": "2026-01-29", "deferred_ref": reference("policy-deferred", DEFERRED_ORDER),
        "decision_at": "2026-01-29T15:40:00-05:00", "registered_at": "2026-01-29T15:50:00-05:00",
        "deferred_at": "2026-01-29T16:01:00-05:00",
    })
    payload["orders"].append(final)
    deferred_plan = plan(TARGET, TERMINAL, DEFERRED_ORDER)
    payload["order_plans"].append(deferred_plan)
    payload["markets"].append(market(NEXT_SIGNAL, TARGET, TERMINAL))
    _, with_deferred = replay(folder, "registered_deferred", bind_primary(payload))
    assert with_deferred[1]["registered_orders"] == second[1]["registered_orders"] + 1
    assert with_deferred[1]["verdict"] == "diagnostic_terminal_ready"
    assert find(with_deferred[0][TARGET][0], session=TERMINAL)["order_outcome"] == "filled"

    del final["deferred_ref"]
    _, no_policy_ref = replay(folder, "unproved_deferred", payload)
    missing = checked_target(no_policy_ref, WIDTH - 1, ("terminal_deferred_policy_unverified",))
    final["deferred_ref"] = reference("policy-deferred", DEFERRED_ORDER)
    payload["order_plans"].remove(deferred_plan)
    try:
        replay(folder, "orphan_deferred", payload)
    except ValueError as exc:
        orphan_error = str(exc)
        assert orphan_error == "Есть зарегистрированное поручение без плана", orphan_error
    else:
        raise AssertionError("Загрузка приняла отложенное поручение без плана")
    return {
        "calendar_order": final_row["order_outcome"], "without_deferred": second[1]["verdict"],
        "registered_deferred": with_deferred[1]["verdict"], "unproved_deferred": missing,
        "orphan_deferred": {"load_rejected": True, "reason": orphan_error},
    }


def run():
    """Возвращает только выводы синтетических проверок, без исторических данных."""
    baseline = fixture()
    with TemporaryDirectory(prefix="s48-synthetic-") as directory:
        folder = Path(directory)
        first, second = replay(folder, "complete", baseline)
        initial = checked_target(first, WIDTH, ())
        assert first[1]["account_complete"] and first[1]["admitted"]

        missing = deepcopy(baseline)
        row = find(missing["markets"], signal=SIGNAL, issue=TARGET, session=SHARED)
        status = row.pop("trade_status")
        failed, _ = replay(folder, "missing_status", missing)
        reduced = checked_target(failed, WIDTH - 1, ("trade_status_unverified",))
        assert not failed[1]["width_pass"] and not failed[1]["admitted"]
        row["trade_status"] = status
        restored, _ = replay(folder, "restored_status", missing)
        recovered = checked_target(restored, WIDTH, ())
        assert restored[1]["admitted"]

        shared_plan = find(baseline["order_plans"], account=ACCOUNT, issue=TARGET, session=SHARED)
        assert shared_plan["order_ids"] == [SHARED_ORDER]
        assert sum(row["session"] == SHARED for row in baseline["orders"]) == 1
        assert first[1]["registered_orders"] == WIDTH + 1 and second[1]["registered_orders"] == 1
        assert all(find(record[0][TARGET][0], session=SHARED)["order_outcome"] == "filled"
                   for record in (first, second))

        empty = deepcopy(baseline)
        empty["orders"] = []
        for plan_row in empty["order_plans"]:
            plan_row.update({"order_ids": [], "kind": "none"})
        unregistered, _ = replay(folder, "no_registered_orders", bind_primary(empty))
        assert unregistered[1]["width_pass"] and not unregistered[1]["account_complete"]
        assert not unregistered[1]["admitted"]
        return {
            "strict_width_sequence": [initial["strict_paths"], reduced["strict_paths"], recovered["strict_paths"]],
            "status_removed": {"signal": SIGNAL, "issue": TARGET, "session": SHARED, **reduced},
            "complete_ordinary_account": first[1]["account_complete"],
            "no_registered_orders": {
                "strict_paths": unregistered[1]["strict_paths"],
                "account_complete": unregistered[1]["account_complete"],
                "admitted": unregistered[1]["admitted"],
            },
            "negative_controls": mutation_checks(folder, baseline),
            "after_close_cash": post_close_cash(folder, baseline),
            "contingent_right": separate_contingent_right(folder, baseline),
            "order_outcomes": order_outcomes(folder, baseline, first),
            "shared_boundary": {"session": SHARED, "physical_orders": 1, "window_links": 2},
            "terminal": terminal_checks(folder, baseline, second),
        }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
