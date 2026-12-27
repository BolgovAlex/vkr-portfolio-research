"""Повтор подготовки двух независимых входов прав и карты пробелов R59"""

import argparse
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE_SHA = "1d7e8fca4d1c0ed89f12509e296e943ff67c216e"
R58 = "research/hq_reviews/r58"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_pins(root):
    from adapter import require

    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split()
        path = root / relative
        require(path.is_file() and not path.is_symlink(), relative, "PINNED_FILE_MISSING", "UNKNOWN")
        require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, relative, "PINNED_SHA256_CHANGED")
    common = load_module("r59_accepted_r58_common", root / R58 / "common.py")
    common.pins("calendar", "actions")
    return common


def build(root, paths, common):
    from adapter import process, require
    from controls import compatibility, proof_examples
    from registry import forensic_tables, load_registry, prepare_path, request_for

    registry = load_registry(root, common)
    repairs, related, links = forensic_tables(root, common, registry)
    rights = load_module("r59_control_r58_rights", root / R58 / "results/sol_3/adapter.py").process
    tables = dict(repair_keys=repairs, related_events=related, source_reconciliation=links)
    documents = {}
    path_status = {}
    for path in paths:
        prepared = prepare_path(registry, path)
        example = request_for(registry, path, "2020-06-12")
        tables[f"{path}/daily_slices"] = prepared
        documents[f"{path}/example"] = {"request": example, "response": process(example)}
        documents[f"{path}/compatibility"] = compatibility(registry, path, rights)
        path_status[path] = dict(daily_slices=len(prepared), keys=sum(r["coverage_keys"] for r in prepared),
                                 events=sum(r["event_rows"] for r in prepared), no_source_row_keys=sum(r["no_source_row_keys"] for r in prepared),
                                 dependent_stops=sum(r["dependent_event_stops"] for r in prepared),
                                 plans_after_horizon=sum(r["known_plans_after_horizon"] for r in prepared))
    if len(paths) == 2:
        nominal = [r["slice_sha256"] for r in tables["nominal/daily_slices"]]
        zero = [r["slice_sha256"] for r in tables["zero/daily_slices"]]
        require(nominal == zero, "actions", "PATH_ACTION_CONTENT_MISMATCH")
    documents["evidence_examples"] = proof_examples(registry, paths[0])
    dividends = [row for row in repairs if not row["unresolved_structure"]]
    basis = [row for row in repairs if row["unresolved_structure"]]
    documents["status"] = dict(
        calculation="ACTIONS_READY", base_sha=BASE_SHA, paths=path_status,
        repair_keys=len(repairs), blocked_dividends=len(dividends), blocked_basis_events=len(basis),
        missing_admitted_amount=sum(row["missing_amount"] for row in dividends),
        missing_admitted_date=sum(row["missing_payment_plan"] for row in dividends),
        missing_event_specific_evidence=sum(row["missing_event_evidence"] for row in repairs),
        price_gap_overlap=sum(row["conditional_rights_blocker"] for row in links),
        price_gaps_without_registered_action=sum(row["event_rows"] == "0" for row in links),
        active_blockers=sum(row["active_at_signal"] for row in repairs),
        first_blocker_if_held=repairs[0]["key"], first_active_blocker_if_held=next(row["key"] for row in repairs if row["active_at_signal"]),
        first_blocker_after_march_if_held=next(row["key"] for row in repairs if row["date"] > "2020-03-31"),
        basis_blocker_if_held=basis[0]["key"], evidence_gate="NEW_ADMISSION_REQUIRED",
    )
    return tables, documents


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    sys.path.insert(0, str(HERE))
    from adapter import PATHS, ActionError, require

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--path", choices=PATHS)
    args = parser.parse_args()
    paths = (args.path,) if args.path else PATHS
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "output", "EXPECTED_EMPTY_DIRECTORY")
    limits = dict(annual_slots="NOT_GRANTED", actual_payment="UNKNOWN", actual_spendability="UNKNOWN", strict="STOP",
                  actual_registry_completeness="UNKNOWN", annual_optimization_calls=0)
    try:
        common = verify_pins(args.root)
        tables, docs = build(args.root, paths, common)
    except (ValueError, KeyError, OSError) as exc:
        issue = exc.issue if isinstance(exc, ActionError) else {"key": "inputs", "reason": str(exc)}
        write_json(args.output / "status.json", dict(**limits, base_sha=BASE_SHA, calculation="STOP", result="UNKNOWN", issues=[issue]))
        raise SystemExit(f"STOP {issue['key']} {issue['reason']}") from exc
    docs["status"].update(limits)
    for name, data in tables.items():
        write_csv(args.output / f"{name}.csv", data)
    for name, data in docs.items():
        write_json(args.output / f"{name}.json", data)


if __name__ == "__main__":
    main()
