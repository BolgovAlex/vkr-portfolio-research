"""Годовая сетка R25 и сверка зависимостей по полному ключу"""

import json
from collections import defaultdict
from typing import NamedTuple

from adapter import PATHS, ActionError, assess_event, process, require, row_key

R58 = "research/hq_reviews/r58"
R59 = "research/hq_reviews/r59"
R25 = "research/hq_reviews/r25"
ACTION_DIR = f"{R25}/results/terra_b/final"
EVENTS = f"{ACTION_DIR}/events.csv"
MODELS = ("H", "B", "M")


def event_key(row):
    return row["signal"], row["date"], row["security_id"]


class Registry(NamedTuple):
    grid: dict
    schedule: list
    days: list
    signal_of: dict
    universe: dict
    coverage: dict
    events: dict
    lines: dict
    reference_coverage: dict


def load_registry(root, common):
    grid = common.calendar()
    days = [day for window_days, _ in grid.values() for day in window_days]
    signals = {day: signal for signal, (window_days, _) in grid.items() for day in window_days}
    universe = defaultdict(list)
    for row in common.read(root / R25 / "inputs/universe.csv"):
        universe[row["signal"]].append(row)
    coverage, events = defaultdict(list), defaultdict(list)
    lines = {}
    for source, slices in ((f"{ACTION_DIR}/coverage.csv", coverage), (EVENTS, events)):
        for line, row in enumerate(common.read(root / source), 2):
            signal, day, sid = event_key(row)
            key = row_key(signal, day, sid)
            require(signals.get(day) == signal, key, "KEY_OUTSIDE_ANNUAL_GRID")
            slices[day].append(row)
            if source == EVENTS:
                require((signal, day, sid) not in lines, key, "DUPLICATE_EVENT_SOURCE")
                lines[signal, day, sid] = line
    outside = common.read(root / ACTION_DIR / "off_grid_events.csv")
    if outside:
        require(False, row_key(*event_key(outside[0])), "UNREGISTERED_OFF_GRID_EVENT")
    split_rows = common.read(root / ACTION_DIR / "splits.csv")
    require(split_rows == [row for day in days for row in events.get(day, ()) if row["event_type"] == "splits"],
            "splits.csv", "BASIS_REGISTER_CONFLICT")
    reference = common.index(common.read(root / R58 / "results/sol_3/output/daily_coverage.csv"), "signal", "date")
    require(reference.keys() == {(signal, day) for day, signal in signals.items()}, "R58/daily", "DATES_MISMATCH")
    schedule = json.loads((root / R59 / "kit/schedule.json").read_text(encoding="utf-8"))
    require(len(schedule) == 72 and len({row["slot"] for row in schedule}) == 72
            and all(row["path"] in PATHS and row["authorization"] == "NOT_GRANTED" for row in schedule),
            "schedule", "SCHEDULE_SCOPE_OR_AUTHORIZATION")
    return Registry(grid, schedule, days, signals, universe, coverage, events, lines, reference)


def request_for(registry, path, day):
    signal = registry.signal_of[day]
    return dict(op="actions", path=path, signal=signal, date=day, universe=registry.universe[signal],
                coverage=registry.coverage.get(day, []), events=registry.events.get(day, []))


def prepare_path(registry, path):
    slots = [slot for slot in registry.schedule if slot["path"] == path]
    expected = [(s, m, days) for s, (days, _) in registry.grid.items() for m in MODELS]
    require([(r["signal"], r["model"], r["days"]) for r in slots] == expected, path, "PATH_SCHEDULE_MISMATCH")
    result = []
    for day in registry.days:
        request = request_for(registry, path, day)
        signal = request["signal"]
        answer = process(request)
        if answer["status"] != "OK":
            issue = answer["issues"][0]
            raise ActionError(answer["status"], issue["key"], issue["reason"])
        action = answer["actions"]
        count, known = len(action["events"]), len(action["coverage"])
        ref = registry.reference_coverage[signal, day]
        require((known, count, known - count, answer["coverage_sha256"]) ==
                (int(ref["coverage_keys"]), int(ref["registered_events"]), int(ref["no_source_row_keys"]), ref["coverage_sha256"]),
                f"{path}/{signal}/{day}", "R58_SLICE_MISMATCH")
        require([row["security_id"] for row in action["universe"]] == registry.grid[signal][1],
                f"{path}/{signal}/{day}", "PINNED_UNIVERSE_MISMATCH")
        result.append(dict(
            path=path, signal=signal, date=day, coverage_keys=known, event_rows=count,
            no_source_row_keys=known - count,
            dependent_event_stops=sum(item.get("if_positive_position") == "STOP" for item in answer["diagnostics"]),
            known_plans_after_horizon=sum(item["reason"] == "PLAN_AFTER_HORIZON" for item in answer["diagnostics"]),
            coverage_sha256=answer["coverage_sha256"], slice_sha256=answer["slice_sha256"],
        ))
    return result


def forensic_tables(root, common, registry):
    events = {event_key(row): row for day in registry.days for row in registry.events.get(day, ())}
    checks = {key: assess_event(row, row_key(*key)) for key, row in events.items()}
    blocked = {key for key, terms in checks.items() if terms.status != "OK"}
    references = common.index(common.read(root / R58 / "results/sol_3/output/dependencies.csv"),
                              "signal", "date", "security_id")
    require(references.keys() == blocked, "R58/dependencies", "BLOCKER_SET_MISMATCH")
    active = {(row["signal"], row["security_id"]): row["active"] == "1"
              for rows in registry.universe.values() for row in rows}
    gaps = common.index(common.read(root / R58 / "results/sol_4/output/gaps.csv"), "signal", "date", "security_id")
    coverage = {event_key(row): row for day in registry.days for row in registry.coverage[day]}
    require(blocked <= gaps.keys(), "R58/gaps", "MISSING_RELATED_PRICE_GAP")
    reconciliation = []
    for key, quote in sorted(gaps.items(), key=lambda item: (item[0][1], item[0][2], item[0][0])):
        require(key in coverage, row_key(*key), "PRICE_GAP_OUTSIDE_RIGHTS_GRID")
        cover, event = coverage[key], events.get(key, {})
        require((quote["r25_event_observation"], quote["r25_event_rows"], quote["r25_event_type"],
                 quote["r25_event_source_status"], quote["r25_event_usability"]) ==
                (cover["source_observation"], cover["event_rows"], event.get("event_type", ""),
                 event.get("source_status", ""), event.get("usability", "")), row_key(*key), "RIGHTS_AND_PRICE_LINK_CONFLICT")
        reconciliation.append(dict(
            signal=key[0], date=key[1], security_id=key[2], event_observation=cover["source_observation"],
            event_rows=cover["event_rows"], conditional_rights_blocker=key in blocked,
            event_source_status=event.get("source_status", ""),
            close_issue=quote["close_issue"], execution_issue=quote["execution_issue"],
            signal_mark_issue=quote["signal_mark_issue"], source_required_repairs=quote["required_repairs"],
        ))

    repairs, related = [], []
    relevant = {key[2] for key in blocked}
    for key, event in sorted(events.items(), key=lambda item: (item[0][1], item[0][2], item[0][0])):
        signal, day, sid = key
        if sid not in relevant:
            continue
        terms, source_line = checks[key], registry.lines[key]
        related.append(dict(signal=signal, date=day, security_id=sid, symbol=event["source_symbol"],
                            class_id=event["v1_security_id"], source_csv_line=source_line, event_type=event["event_type"],
                            source_status=event["source_status"], cash_source_grade=event["cash_source_grade"],
                            per_share_micro=terms.per_share_micro, planned=terms.planned,
                            active_at_signal=active[signal, sid], terms_status=terms.status,
                            actual_payment="UNKNOWN", actual_spendability="UNKNOWN"))
        if key not in blocked:
            continue
        basis = terms.reason == "UNRESOLVED_BASIS"
        ref = references[key]
        require(ref["register_source_line"] == str(source_line) and ref["one_share_status"] == terms.status
                and ref["active_at_signal"] == str(active[signal, sid]), row_key(*key), "R58_BLOCKER_PROVENANCE_MISMATCH")
        needed = ("action_class|effective_date_confirmation|pre_and_post_position_and_price_bases|"
                  "all_share_and_cash_components|fraction_and_booking_terms_if_applicable") if basis else (
                      "dated_cash_entitlement_for_exact_class|nominal_amount_usd_per_share")
        repairs.append(dict(
            key=row_key(*key), signal=signal, date=day, security_id=sid, symbol=event["source_symbol"],
            class_id=event["v1_security_id"], source_path=EVENTS, source_csv_line=source_line,
            source_status=event["source_status"], active_at_signal=active[signal, sid],
            last_active_before_signal=ref["last_active_before_signal"], raw_cash_usd=event["source_cash_usd"],
            raw_split_ratio=event["source_split_ratio"], admitted_share_ratio=event["split_ratio"],
            admitted_cash_usd=event["cash_per_share_usd"], admitted_scheduled_date=event["scheduled_date"],
            missing_amount=not event["cash_per_share_usd"] if not basis else None,
            missing_payment_plan=not event["scheduled_date"] if not basis else None,
            missing_event_evidence=not event["event_evidence"], unresolved_structure=basis,
            minimum_for_nav=needed, additional_for_plan_close="planned_payment_date" if not basis else "admit_position_and_mark_basis",
            actual_payment="UNKNOWN", actual_spendability="UNKNOWN", dependent_status=terms.status,
            position_condition="PRETRADE_SHARES_GT_0", closing_price_issue=gaps[key]["close_issue"],
        ))
    return repairs, related, reconciliation
