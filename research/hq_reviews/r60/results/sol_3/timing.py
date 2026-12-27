"""Условные сроки и требования к доказательствам на закрепленной сетке США"""

import json
from bisect import bisect_left, bisect_right
from datetime import date

from adapter import D20_FIELDS, END, hash_ok, process, require

HQ = "research/hq_reviews"
R58, R59, R60 = (f"{HQ}/r{cycle}" for cycle in (58, 59, 60))
ACTION_FILE = f"{HQ}/r25/results/terra_b/final/events.csv"
REPAIR_FILE = f"{R59}/results/sol_3/output/repair_keys.csv"
REACH_FILE = f"{R59}/results/sol_4/output/gap_reachability.csv"
QUEUE_FILE = f"{R59}/results/sol_4/output/source_queue.csv"


def read_json(root, relative):
    return json.loads((root / relative).read_text(encoding="utf-8"))


def event_key(row):
    return row["signal"], row["date"], row["security_id"]


def key_text(key):
    return "/".join(key)


def parse_locators(root):
    d20 = read_json(root, f"{R60}/references/D20.json")
    d21 = read_json(root, f"{R60}/references/D21.json")
    expected_columns = {name for columns in D20_FIELDS.values() for name in columns}
    require(expected_columns <= set(d20["columns"]) and hash_ok(d20["source_sha256"]), "D20", "REFERENCE_SCHEMA_OR_PIN")
    require(d21["locators"] == [] and "ex_date_queue" in d21["columns"] and hash_ok(d21["source_sha256"]),
            "D21", "UNEXPECTED_REFERENCE_RESULT")
    lookup = {}
    for loc in d20["locators"]:
        key = loc["ex"], loc["expected_id"]
        require(key not in lookup and loc["source"] == "D20" and set(loc["candidates"]) == {"scheduled_pay_date"}
                and loc["date_fields"] == ["ex_date"] and set(loc["id_fields"]) == {"symbol", "security_id"},
                key_text(key), "CONFLICTING_OR_UNEXPECTED_D20_FIELDS")
        lookup[key] = loc
    require(len(lookup) == 3, "D20", "EXPECTED_THREE_LOCATORS")
    return d20, d21, lookup


def schedule_for(signal_grid, event, locator, first_possible_session):
    days = [close for dates, _ in signal_grid.values() for close in dates]
    signals = list(signal_grid)
    day = event["date"]
    plan = locator["candidates"]["scheduled_pay_date"]
    require(day in days and days[-1] == END, day, "EVENT_OR_END_OUTSIDE_CALENDAR")
    pos = bisect_left(days, plan)
    origin = days.index(day)
    paid = days[pos] if pos < len(days) else None
    opening = days[pos + 1] if paid and pos + 1 < len(days) else None
    decision_index = bisect_left(signals, paid) if paid else len(signals)
    first_signal = signals[decision_index] if decision_index < len(signals) else None
    first_order = signal_grid[first_signal][0][0] if first_signal else None
    pending_signals = [s for s in signals if day <= s and (not paid or s < paid)]
    during_pay = next((s for s, (dates, _) in signal_grid.items() if dates[0] == paid), None)
    label = dict(key=key_text(event_key(event)), symbol=event["source_symbol"], security_id=event["security_id"],
                 origin=day, d20_row=locator["row_number"], d20_row_sha256=locator["row_sha256"])
    row = dict(
        **label, first_possible_entry=first_possible_session, planned_locator=plan, locator_status="LOCATOR_ONLY",
        timing_status="CONDITIONAL_PLAN_CLOSE" if paid else "AFTER_HORIZON",
        model_pay_close=paid or "UNKNOWN", first_later_session_open=opening or "UNKNOWN",
        first_signal_with_model_cash=first_signal or "UNKNOWN", first_execution_with_model_cash=first_order or "UNKNOWN",
        pay_on_execution_of_prior_signal=during_pay or "", pending_closes_in_scope=pos - origin,
        pending_closes_until_payment=pos - origin if paid else "UNKNOWN",
        sessions_with_no_cash_at_open=pos - origin + int(paid is not None),
        pending_signals=" ".join(pending_signals), pending_signal_dates=len(pending_signals),
        pending_slots_per_path=len(pending_signals) * 3,
        plan_lag_calendar_days=(date.fromisoformat(plan) - date.fromisoformat(day)).days,
        per_share_micro="UNKNOWN", pre_ex_shares="UNKNOWN_POSSIBLE_POSITIVE",
        year_end_open_right_coefficient=int(paid is None), cumulative_model_cash_credit_coefficient=int(paid is not None),
        open_right_close_sum_coefficient=pos - origin, unavailable_cash_signal_sum_coefficient=len(pending_signals),
        incorrect_pay_open_credit_coefficient=int(paid is not None),
        actual_payment="UNKNOWN", actual_spendability="UNKNOWN", admission="NOT_GRANTED",
    )
    daily = []
    for close in days[origin:]:
        rights = int(paid is None or close < paid)
        cash_before_close = int(paid is not None and close > paid)
        inflow = int(close == paid)
        daily.append(dict(**label, close=close, signal_close=close in signals,
                          open_right_at_close_coefficient=rights, earned_at_close_coefficient=int(close == day),
                          cash_credit_at_close_coefficient=inflow, cumulative_credit_at_close_coefficient=1 - rights,
                          cash_credited_before_session_coefficient=cash_before_close,
                          premature_cash_at_open_coefficient=int(close != day) - cash_before_close,
                          incorrect_pay_open_credit_coefficient=inflow,
                          premature_cash_at_signal_coefficient=rights if close in signals else None))
    return row, daily


def analyse_real_inputs(root, common):
    grid = common.calendar()
    r25 = common.index(common.read(root / ACTION_FILE), "signal", "date", "security_id")
    repairs = common.read(root / REPAIR_FILE)
    reach = common.index(common.read(root / REACH_FILE), "signal", "date", "security_id")
    queue = {row["gap_key"]: row for row in common.read(root / QUEUE_FILE)}
    d20, d21, locators = parse_locators(root)
    disputed = {key for key, row in r25.items() if row["usability"] == "STOP"}
    listed = {event_key(row) for row in repairs}
    require(len(repairs) == len(listed) == 14 and listed == disputed and disputed <= reach.keys(),
            "R25/R59", "DISPUTE_KEY_MISMATCH")
    possible = {key for key in disputed if reach[key]["applicability"] == "NEEDED_IF_HELD"}
    require(set(queue) == {key_text(key) for key in possible} and set(locators) == {key[1:] for key in possible},
            "D20/R59", "LOCATORS_AND_POSSIBLE_POSITIONS_DIFFER")

    dependencies, timings, daily, real_responses, requests = [], [], [], [], []
    for signal, day, sid in sorted(disputed, key=lambda k: (k[1], k[2], k[0])):
        key = signal, day, sid
        label = key_text(key)
        event = r25[key]
        ref = reach[key]
        applicability = ref["applicability"]
        basis = event["event_type"] == "splits"
        locator = locators.get((day, sid))
        require(applicability in ("NEEDED_IF_HELD", "ZERO_WITHOUT_ENTRY", "ZERO_AFTER_EXIT"), label, "UNEXPECTED_REACHABILITY")
        possible_quantity = applicability == "NEEDED_IF_HELD"
        require(possible_quantity == bool(locator) and (ref["requires_source_if_held"] == "YES") == possible_quantity,
                label, "DEPENDENCY_MISMATCH")
        request = dict(op="dividend", date=day, security_id=sid, original=event, evidence={"locator": locator} if locator else {})
        response = process(request)
        require(response["status"] in ("STOP", "UNKNOWN") and "candidate" not in response
                and response["issues"][0]["key"] == label, label, "REAL_EVENT_WAS_ADMITTED")
        real_responses.append(dict(key=label, symbol=event["source_symbol"], **response))
        dependencies.append(dict(
            key=label, signal=signal, date=day, security_id=sid, symbol=event["source_symbol"],
            action_type=event["event_type"], active_at_signal=ref["cohort"] == "ACTIVE", applicability=applicability,
            pre_ex_quantity_on_reached_path="POSSIBLE_POSITIVE_UNKNOWN" if possible_quantity else "0",
            witness_rule=ref["witness_rule"], witness_signal=ref["witness_signal"], witness_session=ref["witness_session"],
            witness_limit_cents=ref["witness_limit_cents"], witness_close_cents=ref["witness_price_cents"],
            witness_sale_release=ref["witness_release"],
            earlier_gate_status=ref["previous_gate_status"], earlier_gate_date=ref["previous_gate_date"],
            if_positive_position="STOP_BASIS" if basis else "STOP_DIVIDEND_TERMS",
            new_right_on_reached_path=("NO_BASIS_DEPENDENCY_AT_ZERO_POSITION" if basis else
                                       "UNKNOWN_IF_HELD" if possible_quantity else "NO_NEW_RIGHT_AT_ZERO_POSITION"),
            prior_open_rights="CARRY_BY_ORIGIN_AND_PLAN",
            admitted_per_share="UNKNOWN", admitted_pay_plan="UNKNOWN",
            plan_locator=locator["candidates"]["scheduled_pay_date"] if locator else "",
            actual_payment="UNKNOWN", actual_spendability="UNKNOWN",
        ))
        if locator:
            row, detailed = schedule_for(grid, event, locator, queue[label]["entry_session_witness"])
            timings.append(row)
            daily.extend(detailed)
            requests.append(dict(
                key=label, symbol=event["source_symbol"], r25_class_id=event["v1_security_id"], exact_ex=day,
                d20_source_sha256=d20["source_sha256"], d20_row=locator["row_number"], d20_row_sha256=locator["row_sha256"],
                planned_locator=locator["candidates"]["scheduled_pay_date"], amount="UNKNOWN",
                missing_fields=response["missing_fields"], admission="NOT_GRANTED",
            ))
    require(sum(row["active_at_signal"] for row in dependencies) == 3 and sum(row["event_type"] == "splits" for row in r25.values()) == 1,
            "R25/R59", "ACTIVE_OR_BASIS_SCOPE_MISMATCH")
    return dict(dependencies=dependencies, payment_timing=timings, timing_coefficients=daily), dict(
        real_validation=real_responses, next_evidence=dict(
            status="UNKNOWN", exact_rows=requests, d21_source_sha256=d21["source_sha256"], d21_matches=0,
            d21_alternative_ex_column="ex_date_queue", documented_field_groups=D20_FIELDS,
            provider_check="gross_historical = legacy_nominal = raw × documented_raw_to_historical_factor_when_present",
            basis_note="Сумма относится к одной номинальной акции соответствующего класса на дату ex",
            actual_broker_review="Подтвердить привязку к счету, чистое зачисление, время и доступную сумму в валюте счета",
        )
    )
