"""Искусственные журналы и границы покрытия условных режимов"""

from datetime import date, timedelta
from fractions import Fraction

import adapter
from adapter import require
from roster import MODELS, MODES, continuation


MASSES = {0: Fraction(1, 9), 1: Fraction(4, 9), 2: Fraction(4, 9)}
CAPITAL_MICRO = 100_000 * 1_000_000
LIMIT_MICRO = 25_000 * 1_000_000
TAIL = Fraction(1, 20)
COMMAND_MS = 120_000
ATTEMPT_MS = 6_000_000
SYNTHETIC_ISSUE = "SYNTHETIC.EXIT"
SYNTHETIC_START = date(2031, 1, 1)


def synthetic_dates(stage):
    return tuple((SYNTHETIC_START + timedelta(days=t)).isoformat() for t in range(adapter.TOTAL[stage] + 1))


def synthetic_rows(stage, count):
    return [{"date": stamp, "status": "OK", "close_verified": True, "receipt": f"SYNTHETIC.{i}"}
            for i, stamp in enumerate(synthetic_dates(stage)[1:count + 1], 1)]


def event_at(stage, step, **changes):
    rows = synthetic_rows(stage, step)
    rows[-1].update(changes)
    return rows


def clock_due(clock):
    return (clock.get("command_ms", 0) >= COMMAND_MS or clock.get("attempt_ms", 0) >= ATTEMPT_MS
            or clock.get("wall_left_ms", 1) <= 0)


def observed_outcome(record):
    """Классифицировать только предъявленные доказательства вымышленного события"""
    for field, event in (("source_ok", "SOURCE_CONFLICT"), ("proof_ok", "PROOF_ERROR"),
                         ("prefix_ok", "PREFIX_MISMATCH"), ("ledger_ok", "LEDGER_MISMATCH")):
        if record.get(field, True) is not True:
            return event
    clock = record.get("clock", {})
    if clock_due(clock):
        return "CLOCK" if clock.get("clean") is True else "UNCLASSIFIED"
    status = record["status"]
    if status == "OK" and record["close_verified"] is True:
        return "OK"
    if status == "UNKNOWN" and record.get("expected_gap") is True and record.get("dependent") is True:
        return "DEPENDENT_UNKNOWN"
    if (status == "REFUSAL" and record.get("key") == SYNTHETIC_ISSUE
            and type(record.get("fill")) is int and record["fill"] == 0):
        before, after = record.get("held_before"), record.get("held_after")
        if record.get("required_exit") is True and type(after) is int and after > 0:
            return "REQUIRED_EXIT"
        if (record.get("required_exit") is False and record["close_verified"] is True
                and type(before) is int and type(after) is int and before == after >= 0
                and all(type(record.get(field)) is int and record[field] == 0 for field in ("cash_delta", "pending_delta"))):
            return "ORDINARY_REFUSAL"
    return "UNCLASSIFIED"


def inspect_log(stage, records, *, start_confirmed=True):
    calendar = synthetic_dates(stage)
    if not start_confirmed:
        event = "SOURCE_CONFLICT"
        return {"stage": stage, "outcome": event, "completed": 0, "last_verified": "", "first_unverified": calendar[0],
                "attempt_spent": 1, **continuation(stage, event, 0)}
    completed = 0
    outcome = "OK"
    first_unverified = ""
    for index, row in enumerate(records, 1):
        stamp = calendar[index] if index < len(calendar) else ""
        outcome = observed_outcome(row) if stamp and row["date"] == stamp else "SOURCE_CONFLICT"
        if outcome in adapter.CONTINUE | {"REQUIRED_EXIT"} and row["close_verified"] is True:
            completed = index
        else:
            first_unverified = stamp
        if outcome not in adapter.CONTINUE:
            if outcome == "REQUIRED_EXIT":
                first_unverified = stamp
            if index != len(records):
                outcome = "LEDGER_MISMATCH"
            break
    return {"stage": stage, "outcome": outcome, "completed": completed, "last_verified": calendar[completed],
            "first_unverified": first_unverified, "attempt_spent": 1, **continuation(stage, outcome, completed)}


def prefix_gate(reference, recorded, claimed_event="OK"):
    """Сверить сохраненные строки перед выходом из первых 22 переходов"""
    checked = adapter.TOTAL["prefix"]
    clean = (len(reference) == len(recorded) == checked
             and inspect_log("prefix", reference)["action"] == "ACCEPT"
             and inspect_log("prefix", recorded)["action"] == "ACCEPT"
             and reference == recorded)
    outcome = claimed_event if clean else "PREFIX_MISMATCH"
    completed = inspect_log("prefix", recorded)["completed"] if len(recorded) <= checked else 0
    return {"stage": "year", "outcome": outcome, "claimed_outcome": claimed_event, "completed": completed,
            "last_verified": synthetic_dates("year")[completed], "first_unverified": "" if clean else "prefix_gate",
            "attempt_spent": 1, **continuation("year", outcome, completed)}


def synthetic_checks():
    ordinary = {"status": "REFUSAL", "key": SYNTHETIC_ISSUE, "required_exit": False, "fill": 0,
                "held_before": 7, "held_after": 7, "cash_delta": 0, "pending_delta": 0}
    mandatory = {**ordinary, "required_exit": True}
    gap = {"status": "UNKNOWN", "close_verified": False, "expected_gap": True, "dependent": True}
    specs = (
        ("ORDINARY_REFUSAL", "prefix", event_at("prefix", 1, **ordinary), "NEXT"),
        ("REQUIRED_EXIT_EARLY", "prefix", event_at("prefix", 1, **mandatory), "LOCAL_STOP"),
        ("REQUIRED_EXIT_LAST_PREFIX_CLOSE", "prefix", event_at("prefix", 22, **mandatory), "LOCAL_STOP"),
        ("MISSING_DEPENDENT_QUOTE_EARLY", "prefix", event_at("prefix", 8, **gap), "LOCAL_STOP"),
        ("MISSING_DEPENDENT_QUOTE_LAST_PREFIX", "prefix", event_at("prefix", 22, **gap), "LOCAL_STOP"),
        ("MISSING_DEPENDENT_QUOTE_AFTER_PREFIX", "year", event_at("year", 23, **gap), "LOCAL_STOP"),
        ("MISSING_WITHOUT_PROVEN_DEPENDENCE", "prefix", event_at("prefix", 8, **{**gap, "dependent": False}), "GLOBAL_STOP"),
        ("PROOF_ERROR_CLAIMED_LOCAL", "prefix", event_at("prefix", 8, **gap, proof_ok=False), "GLOBAL_STOP"),
        ("LEDGER_ERROR", "year", event_at("year", 24, ledger_ok=False), "GLOBAL_STOP"),
        ("CALENDAR_REPLACED", "prefix", event_at("prefix", 3, date="2031-02-01"), "GLOBAL_STOP"),
        ("COMMAND_CLOCK_EXACT", "prefix", event_at("prefix", 2, close_verified=False,
                                                 clock={"command_ms": COMMAND_MS, "clean": True}), "TIME_STOP"),
        ("ATTEMPT_CLOCK_EXACT", "year", event_at("year", 24, close_verified=False,
                                               clock={"attempt_ms": ATTEMPT_MS, "clean": True}), "TIME_STOP"),
        ("WALL_CLOCK_EXACT", "year", event_at("year", 24, close_verified=False,
                                            clock={"wall_left_ms": 0, "clean": True}), "TIME_STOP"),
        ("CLOCK_AND_SHARED_CONFLICT", "prefix", event_at("prefix", 3, **gap, source_ok=False,
                                                       clock={"command_ms": COMMAND_MS, "clean": True}), "GLOBAL_STOP"),
        ("DIRTY_CLOCK", "prefix", event_at("prefix", 2, close_verified=False,
                                         clock={"command_ms": COMMAND_MS + 1, "clean": False}), "GLOBAL_STOP"),
        ("ACCEPT_PREFIX_ONLY", "prefix", synthetic_rows("prefix", 22), "ACCEPT"),
        ("ACCEPT_FULL_SYNTHETIC_YEAR", "year", synthetic_rows("year", 252), "ACCEPT"),
    )
    result = []

    def save(name, value, expected):
        require(value["action"] == expected, name, "Неожиданная классификация искусственного журнала")
        result.append({"case": name, "expected_action": expected, "synthetic": 1,
                       "local_detected_by_short_control": int(value["stage"] == "prefix" and value["action"] == "LOCAL_STOP"),
                       **value})

    for name, stage, records, expected in specs:
        save(name, inspect_log(stage, records), expected)
    save("START_CONFIRMATION_LOST", inspect_log("prefix", [], start_confirmed=False), "GLOBAL_STOP")
    anchor = synthetic_rows("prefix", 22)
    changed = [*anchor[:-1], {**anchor[-1], "receipt": "SYNTHETIC.REPLACEMENT"}]
    save("MATCHED_PREFIX_GATE", prefix_gate(anchor, anchor.copy()), "NEXT")
    save("PREFIX_REPLACED_CLAIMED_LOCAL", prefix_gate(anchor, changed, "DEPENDENT_UNKNOWN"), "GLOBAL_STOP")
    save("NO_PREFIX_PROOF_CLAIMED_LOCAL", prefix_gate(anchor, anchor[:-1], "DEPENDENT_UNKNOWN"), "GLOBAL_STOP")

    first = inspect_log("prefix", event_at("prefix", 5, **mandatory))
    second = inspect_log("prefix", event_at("prefix", 3, **gap))
    common = min(first["completed"], second["completed"])
    paths = [{"synthetic_model": model, "own_action": state["action"], "own_completed": state["completed"],
              "own_last_verified": state["last_verified"], "common_completed": common,
              "last_shared_verified": synthetic_dates("prefix")[common], "yearly_outcome": "UNKNOWN"}
             for model, state in (("H", first), ("B", second))]
    return result, paths


def receipt(regime, model, capital):
    return {"regime": regime, "model": model, "stage": "year", "completed": adapter.TOTAL["year"],
            "last_verified": synthetic_dates("year")[-1], "terminal_micro": capital}


def coverage_after(seats, stops, submitted_receipts):
    """Границы покрытия при заданных остановках и предъявленных полных исходах"""
    last_year = {seat.path: seat.slot for seat in seats if seat.stage == "year" and seat.window == 12}
    by_slot = {seat.slot: seat for seat in seats}
    seen = 0
    stopped = set()
    final = "LOCAL_STOP"
    events = []
    for slot, outcome, completed in stops:
        require(final == "LOCAL_STOP" and slot in by_slot and slot > seen, str(slot), "Нарушена последовательность остановок")
        seat = by_slot[slot]
        require(seat.path not in stopped and seat.through_signal <= completed <= seat.through_end,
                str(slot), "Место исключено или число переходов вне окна")
        result = continuation(seat.stage, outcome, completed)
        final = result["action"]
        require(final in ("LOCAL_STOP", "TIME_STOP", "GLOBAL_STOP"), str(slot), "Ожидается остановка")
        if final == "LOCAL_STOP":
            stopped.add(seat.path)
        seen = slot
        events.append({"slot": slot, "regime": seat.regime, "model": seat.model, "stage": seat.stage, "window": seat.window,
                       "completed": completed, "outcome": outcome, "action": final,
                       "skip_year": int(result["skip_year"]), "retain_complete": int(result["retain_complete"])})
    certified = {}
    for item in submitted_receipts:
        path = item["regime"], item["model"]
        require(path in last_year and path not in certified and path not in stopped and last_year[path] < seen,
                str(path), "Исход не подтвержден до остановки либо принадлежит закрытому пути")
        require(item == receipt(*path, item["terminal_micro"]) and type(item["terminal_micro"]) is int and item["terminal_micro"] >= 0,
                str(path), "Ожидается полный искусственный исход с последней сверенной датой")
        certified[path] = item["terminal_micro"]
    prior = {path for path, number in last_year.items() if number < seen and path not in stopped}
    require(certified.keys() == prior, "receipts", "В описи пропущено доказательство уже пройденного независимого года")

    kept = certified if final != "GLOBAL_STOP" else {}
    possible = set(kept)
    if final == "LOCAL_STOP":
        possible.update(path for path, number in last_year.items() if number > seen and path not in stopped)
    return events, kept, possible


def coverage_examples(seats):
    coordinates = {(seat.regime, seat.stage, seat.model, seat.window): seat.slot for seat in seats}
    lower_than_limit = receipt(0, "H", 74_000 * 1_000_000)
    equal_to_limit = receipt(0, "M", 75_000 * 1_000_000)
    positive = receipt(0, "B", 105_000 * 1_000_000)
    another = receipt(1, "H", 101_200 * 1_000_000)
    b0 = (0, "prefix", "B", 2)
    h0 = (0, "prefix", "H", 2)
    pause = (1, "prefix", "M", 2)
    specs = (
        ("LOCAL_PREFIX_AND_LOCAL_YEAR",
         ((b0, "DEPENDENT_UNKNOWN", 21), ((1, "year", "H", 6), "REQUIRED_EXIT", 105)),
         (lower_than_limit, equal_to_limit)),
        ("TWO_LOCAL_ON_H",
         ((h0, "REQUIRED_EXIT", 22), ((1, "year", "H", 2), "DEPENDENT_UNKNOWN", 21)), (positive, equal_to_limit)),
        ("LOCAL_AND_PURE_CLOCK",
         ((b0, "DEPENDENT_UNKNOWN", 21), (pause, "CLOCK", 21)), (lower_than_limit, equal_to_limit)),
        ("LOCAL_AND_SHARED_BREAK",
         ((b0, "DEPENDENT_UNKNOWN", 21), (pause, "PREFIX_MISMATCH", 21)), (lower_than_limit, equal_to_limit)),
        ("LOCAL_AFTER_LAST_YEAR_DECISION",
         (((0, "year", "H", 12), "REQUIRED_EXIT", 250), ((1, "year", "B", 6), "DEPENDENT_UNKNOWN", 105)),
         (positive, equal_to_limit, another)),
        ("PURE_CLOCK_AFTER_H0",
         (((0, "year", "B", 1), "CLOCK", 0),), (lower_than_limit,)),
    )
    stops_out, books_out, pairs_out = [], [], []
    for name, named, certificates in specs:
        stops = [(coordinates[key], outcome, done) for key, outcome, done in named]
        events, kept, possible = coverage_after(seats, stops, certificates)
        final = events[-1]["action"]
        stops_out.extend({"case": name, **event} for event in events)
        for model in MODELS:
            known = {mode for mode in MODES if (mode, model) in kept}
            potential = {mode for mode in MODES if (mode, model) in possible}
            missing = sum(MASSES[mode] for mode in MODES if mode not in known)
            bad = sum(MASSES[mode] for mode in known if CAPITAL_MICRO - kept[mode, model] > LIMIT_MICRO)
            upper = bad + missing
            books_out.append({
                "case": name, "action_at_last_event": final, "model": model,
                "outcomes_min": len(known), "outcomes_max": len(potential),
                "confirmed_regimes": "|".join(map(str, sorted(known))), "possible_regimes": "|".join(map(str, sorted(potential))),
                "known_terminal_micro": "|".join(str(kept[mode, model]) for mode in sorted(known)),
                "missing_mass_min": str(sum(MASSES[mode] for mode in MODES if mode not in potential)),
                "missing_mass_max": str(missing), "bad_mass_lower": str(bad), "bad_mass_upper": str(upper),
                "loss_limit_verdict": ("UNKNOWN" if final == "GLOBAL_STOP"
                                       else "FAIL" if bad > TAIL else "PASS" if upper <= TAIL else "UNKNOWN"),
                "point_risk_status": "UNKNOWN" if len(known) < 3 else "FULL_MEASURE_AVAILABLE",
            })
        for left, right in (("B", "M"), ("H", "M"), ("B", "H")):
            paired = [mode for mode in MODES if (mode, left) in kept and (mode, right) in kept]
            pairs_out.append({"case": name, "pair": f"{left}-{right}", "matched_regimes": "|".join(map(str, paired)),
                              "matched_count_min": len(paired),
                              "matched_count_max": sum((mode, left) in possible and (mode, right) in possible for mode in MODES)})
    return stops_out, books_out, pairs_out
