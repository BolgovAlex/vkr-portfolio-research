"""Проверить сборку входа решения R26 Sol 1 и сохраненные подачи R25"""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from cases import CASE_FIELDS, FE, examples, exercise
from checks import (
    EARLY, ORDERS, SIGNALS, SOL1, LockedInputs, compare_archive, load_market,
    load_snapshot, run_submission, write_table,
)
from decision import HOLDINGS, MARKS, MODELS, STATE, Refusal, prepare, require


MANIFEST_SHA = "ac53fa87220d912461a3346a155b291baf84b318a5c8af63e5674c1ead684773"
ISSUE_FIELDS = ("kind", "model", "signal", "security_id", "input_key", "action", "status", "reason")
INPUT_ERRORS = (ValueError, KeyError, TypeError, ArithmeticError, csv.Error, OSError)


def record(issues, action, error, fallback=(), kind="module"):
    refusal = isinstance(error, Refusal)
    key = error.key if refusal else fallback
    status = error.status if refusal else ("UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
    context = key if key and key[0] in MODELS else fallback
    model, signal = (*context, "", "")[:2]
    sid = context[-1] if len(context) >= 3 else ""
    issues.append(dict(kind=kind, model=model, signal=signal, security_id=sid,
                       input_key="/".join(str(part or "") for part in key), action=action,
                       status=status, reason=str(error)))


def checked(action, issues, function, key=()):
    try:
        return function()
    except INPUT_ERRORS as err:
        record(issues, action, err, key)
        return None


def restore_source_issues(inputs, cuts, issues):
    source = inputs.table(f"{SOL1}/issues.csv", "signal", "security_id")
    for (signal, sid), row in source.items():
        quote = next((mark for mark in cuts[signal].marks if mark["security_id"] == sid), None) if signal in cuts else None
        reason = row["reason"]
        if quote is not None:
            require(quote["admission"] == row["status"], (signal, sid), "статус отметки и описи проблем расходится")
            reason += f" ({quote['mark_status']})"
        issues.append(dict(kind="source", model="", signal=signal, security_id=sid,
                           input_key=f"{signal}/{sid}", action="вход при активном выпуске или положительном остатке",
                           status=row["status"], reason=reason))


def prepare_short(inputs, cuts, issues):
    snapshot = checked("проверить полноту короткого опыта", issues, lambda: load_snapshot(inputs))
    if snapshot is None:
        return []
    states, positions = snapshot
    packets = []
    for signal in EARLY:
        cut = cuts[signal]
        for model in MODELS:
            key = model, signal
            packet = checked("подготовить вход короткого опыта", issues, lambda: prepare(
                states[key], positions[key], inventory_complete=True, inventory_as_of_utc=f"{signal}T23:00:00+00:00",
                window=cut.window, universe=cut.universe, marks=cut.marks,
            ), key)
            if packet is not None:
                packets.append(packet)
    return packets


def short_submissions(inputs, packets, issues):
    computed = []
    with TemporaryDirectory(prefix="r26-sol1-r20-") as directory:
        for packet in packets:
            key = packet.state["model"], packet.state["signal"]
            result = checked("проверить подачу с доказанной целью через R20", issues,
                             lambda: run_submission(inputs, packet, Path(directory) / "_".join(key)), key)
            if result is not None:
                computed.append((packet, *result))

    submissions, orders, matches = [], [], 0
    for packet, rows, sent in computed:
        key = packet.state["model"], packet.state["signal"]
        submissions.extend(rows)
        orders.extend(sent)
        result = checked("сверить состояние и подачу с архивом", issues,
                         lambda: compare_archive(inputs, packet, rows, sent), key)
        matches += result is True
    return submissions, orders, matches


def synthetic(cuts, issues):
    observed = []
    for case in examples(cuts):
        key = case.model, case.signal, case.security_id
        row = checked("проверить искусственный вход", issues, lambda: exercise(case, cuts[case.signal]), key)
        if row is not None:
            observed.append(row)
            if not row["match"]:
                record(issues, "проверить искусственный вход",
                       Refusal("STOP", key, f"{case.name}: неожиданный исход {row['observed']}"), key)
    return observed


def classify(statuses):
    statuses = set(statuses)
    return "STOP" if "STOP" in statuses else ("UNKNOWN" if "UNKNOWN" in statuses else "PASS")


def report_for(packets, submissions, orders, matches, fixtures, issues, inputs):
    fe = next((row for row in submissions if (row["model"], row["signal"], row["security_id"])
               == ("H", "2020-01-31", FE)), None)
    fe_counts = {k: int(fe[k]) for k in ("held_shares", "target", "raw", "sent")} if fe is not None else {}
    if not any(row["kind"] == "module" for row in issues):
        shape = len(packets), len(submissions), len(orders), matches, len(fixtures)
        if shape != (6, 106, 64, 6, 36) or fe_counts != dict(held_shares=148, target=202, raw=54, sent=27):
            record(issues, "сверить размеры и FE", Refusal("STOP", ("coverage",), f"неполная проверка: {shape}, FE {fe_counts}"))
    return {
        "status": classify(row["status"] for row in issues if row["kind"] == "module"),
        "source_status": classify(row["status"] for row in issues if row["kind"] == "source"),
        "python": platform.python_version(),
        "prepared_states": len(packets),
        "matched_states_and_packets": matches,
        "holdings": sum(len(packet.holdings) for packet in packets),
        "submission_rows": len(submissions),
        "nonzero_submissions": len(orders),
        "synthetic_cases": len(fixtures),
        "matched_synthetic_cases": sum(row["match"] for row in fixtures),
        "fe": fe_counts,
        "input_sha256_matches": len(inputs.verified) if inputs is not None else 0,
        "new_decisions": 0, "fills": 0, "optimizer_runs": 0, "risk_runs": 0,
    }


def calculate(root):
    issues = []
    inputs = checked("проверить манифест", issues, lambda: LockedInputs(root, HERE / "manifest.json", MANIFEST_SHA))
    packets, submissions, orders, fixtures, matches = [], [], [], [], 0
    if inputs is not None:
        cuts = checked("подготовить готовые срезы по ключам", issues, lambda: load_market(inputs))
        checked("сохранить исходные статусы", issues, lambda: restore_source_issues(inputs, cuts or {}, issues))
        if cuts is not None:
            packets = prepare_short(inputs, cuts, issues)
            submissions, orders, matches = short_submissions(inputs, packets, issues)
            fixtures = synthetic(cuts, issues)
    report = report_for(packets, submissions, orders, matches, fixtures, issues, inputs)
    return packets, submissions, orders, fixtures, issues, report


def emit(out, packets, submissions, orders, fixtures, issues, report):
    marks = {}
    for packet in packets:
        for row in packet.marks:
            marks[row["signal"], row["security_id"]] = row
    tables = (
        ("marks.csv", MARKS, marks.values()),
        ("holdings.csv", HOLDINGS, (row for packet in packets for row in packet.holdings)),
        ("state.csv", STATE, (packet.state for packet in packets)),
        ("submissions.csv", SIGNALS, submissions),
        ("orders.csv", ORDERS, orders),
        ("cases.csv", CASE_FIELDS, fixtures),
        ("issues.csv", ISSUE_FIELDS, issues),
    )
    hashes = {}
    for name, fields, rows in tables:
        path = out / name
        write_table(path, fields, rows)
        hashes[name] = sha256(path.read_bytes()).hexdigest()
    report["output_sha256"] = hashes
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{report['status']} Sol 1: {report['matched_states_and_packets']} states, "
          f"{report['submission_rows']} submission rows, {report['matched_synthetic_cases']} cases, "
          f"source {report['source_status']}")
    return int(report["status"] != "PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        args.out.mkdir()
        return emit(args.out, *calculate(args.root.resolve()))
    except OSError as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
