"""R58, годовая ведомость прав и локальные примеры для общей сборки"""

import argparse
import csv
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE_SHA = "a244ab27e77a31bbaf8646dca5916e8eb1e9ed59"
R58 = "research/hq_reviews/r58"


def verify_pins(root):
    from adapter import require

    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split()
        path = root / relative
        require(path.is_file() and not path.is_symlink(), relative, "PINNED_FILE_MISSING", "UNKNOWN")
        require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, relative, "PINNED_SHA256_CHANGED")
    spec = importlib.util.spec_from_file_location("r58_hq_pinned_common", root / R58 / "common.py")
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    common.pins("calendar", "actions")
    return common


def build(root, common):
    from adapter import process, require
    from annual import dependencies, fixture, indexed_slices, month_table, registry
    from controls import MARCH_END, check_archive

    (windows, days, dates_to_signal, universe, coverage, events, lines, daily) = indexed_slices(root, common)
    register = registry(events, universe, lines, days, windows)
    slices = days, dates_to_signal, universe, coverage, events
    blockers = dependencies(register, slices)
    months = month_table(windows, register, daily)
    control = check_archive(root, common, register, daily, days)
    example_request = fixture("2020-02-06", *slices, {"CUSIP.337932107": 1})
    response = process(example_request)
    require(response["status"] == "OK", "example", "ADAPTER_EXAMPLE_FAILED")

    known = [r for r in register if r["terms_status"] == "OK"]
    inside = [r for r in known if r["first_model_close"]]
    beyond = [r for r in known if not r["first_model_close"]]
    max_session_wait = max(r["wait_sessions_to_model_close"] for r in inside)
    max_calendar_wait = max(r["wait_calendar_days_to_model_close"] for r in inside)
    early_cash_max = max(known, key=lambda r: r.get("advance_credit_overstatement_micro_per_share", -1))
    result = dict(
        calculation="STATIC_REGISTER_COMPLETE", base_sha=BASE_SHA, contract="R58.1", plan="PLAN_CLOSE",
        sessions=len(days), signals=len(windows), year_end=days[-1], coverage_keys=sum(r["coverage_keys"] for r in daily),
        no_source_row_keys=sum(r["no_source_row_keys"] for r in daily), events=len(register), supported=len(known),
        modeled_payout_within_horizon=len(inside), non_session_plan_rolls=sum(bool(r["rollover_calendar_days"]) for r in inside),
        after_horizon=len(beyond), after_horizon_micro_sum_one_share_per_event=sum(r["per_share_micro"] for r in beyond),
        known_with_next_signal=sum(bool(r["next_signal"]) for r in known),
        open_after_nearest_signal=sum(r.get("carried_past_next_signal") is True for r in known),
        paid_by_nearest_signal=sum(r.get("carried_past_next_signal") is False for r in known),
        max_advance_cash_micro_per_share=early_cash_max["advance_credit_overstatement_micro_per_share"],
        max_advance_cash_key=early_cash_max["date"] + "/" + early_cash_max["security_id"],
        max_advance_cash_signal=early_cash_max["next_signal"],
        max_wait_sessions_within_horizon=max_session_wait, max_wait_calendar_days_within_horizon=max_calendar_wait,
        longest_by_sessions=[r["date"] + "/" + r["security_id"] for r in inside
                             if r["wait_sessions_to_model_close"] == max_session_wait],
        longest_by_calendar_days=[r["date"] + "/" + r["security_id"] for r in inside
                                  if r["wait_calendar_days_to_model_close"] == max_calendar_wait],
        conditional_blockers=len(blockers), blockers_active_at_signal=sum(r["active_at_signal"] for r in blockers),
        first_blocker_if_held=blockers[0]["key"],
        first_blocker_after_march_if_held=next(r["key"] for r in blockers if r["date"] > MARCH_END),
        first_active_blocker_if_held=next(r["key"] for r in blockers if r["active_at_signal"]),
        first_basis_blocker_if_held=next(r["key"] for r in blockers if r["issue"] == "UNRESOLVED_BASIS"),
        example_scope="SYNTHETIC_ACCOUNT_REGISTERED_SESSION",
    )
    return (dict(register=register, dependencies=blockers, monthly=months, daily_coverage=daily),
            dict(status=result, control=control, example={"request": example_request, "response": response}))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_table(path, data):
    fields = list(dict.fromkeys(field for row in data for field in row))
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(HERE))
    from adapter import ContractError, require

    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "output", "EXPECTED_EMPTY_DIRECTORY")
    restrictions = dict(annual_slots="NOT_GRANTED", annual_calls=0, strict="STOP", actual_payment_date="UNKNOWN",
                        actual_payment_amount_micro="UNKNOWN", actual_spendability="UNKNOWN",
                        real_event_completeness="UNKNOWN", scope="STATIC_R25_REGISTER_ONLY")
    try:
        common = verify_pins(args.root)
        admission = json.loads((args.root / R58 / "ADMISSION.json").read_text(encoding="utf-8"))
        require(admission["annual_scope"] == "STATIC_ADAPTERS_ONLY" and admission["annual_calls"] == 0,
                "ADMISSION", "STATIC_SCOPE_MISMATCH")
        tables, documents = build(args.root, common)
    except (ValueError, KeyError, OSError) as exc:
        issue = exc.issue if isinstance(exc, ContractError) else {"key": "inputs", "reason": str(exc)}
        write_json(args.output / "status.json", dict(**restrictions, base_sha=BASE_SHA, calculation="STOP",
                                                   result="UNKNOWN", issues=[issue]))
        raise SystemExit(f"STOP {issue['key']} {issue['reason']}") from exc
    documents["status"].update(restrictions)
    for name, table in tables.items():
        write_table(args.output / f"{name}.csv", table)
    for name, document in documents.items():
        write_json(args.output / f"{name}.json", document)


if __name__ == "__main__":
    main()
