import csv
import json
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment
import journal
import report


BASE = "126d30812db1de4948be44498aca8fe1b5fd90ee"
HERE = Path(__file__).resolve().parent
MODELS = ("C", "E")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        try:
            actual = digest(root / file)
        except FileNotFoundError:
            return pins, {"key": file, "status": "UNKNOWN", "reason": "Отсутствует закрепленный вход"}
        if actual != expected:
            return pins, {"key": file, "status": "STOP", "reason": "Не совпадает SHA-256 входа"}
        pins[file] = actual
    return pins, None


def check_market_inputs():
    """Только чтение срезов и сверка подписей, без передачи позиций"""
    pins = adapter.pinned_manifest()
    rows = []
    for path in adapter.feed_module().PATHS:
        source = adapter.feed_module().Feed(path)
        adapter.validate_calendar("C", source.windows, pins)
        for w in source.windows:
            signal = w["signal"]
            adapter.validate_signal(pins, signal, source.at_signal(signal))
            rows.append({"path": path, "kind": "signal", "signal": signal, "date": signal, "status": "OK",
                         "signal_sha256": pins["signals"][signal], "actions_sha256": "", "prices_sha256": "", "pair_sha256": ""})
            for when in w["days"]:
                adapter.validate_inputs(pins, signal, when, source.inputs(signal, when))
                item = pins["sessions"][when]
                rows.append({"path": path, "kind": "session", "signal": signal, "date": when, "status": "OK",
                             "signal_sha256": "", "actions_sha256": item["actions"], "prices_sha256": item["prices"],
                             "pair_sha256": item["pair"] or ""})
    return rows


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_journal(path, rows):
    canonical = adapter.bridge().walker().canonical
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(canonical(row) + "\n")


def initial_decision_checks(current, repeated):
    baseline = current["E"]
    original = baseline.rows[0]["packet"]
    assert len(original["orders"]) == 16 and original["evidence"]["buy_cash_factor"] == "1"
    relabeled = tuple(experiment.reseal(experiment.relabel_cash_as_e(fixture.rows))
                      for fixture in (current["C"], repeated["C"]))
    empty_orders = []
    for _ in range(2):
        answer, fixture = experiment.execute("E", "missing_initial_buys")
        packet = fixture.rows[0]["packet"]
        assert answer["status"] == "OK" and not packet["orders"] and packet["reserve_micro"] == 0
        assert packet["targets"] == original["targets"] and packet["evidence"] == original["evidence"]
        empty_orders.append(experiment.reseal(fixture.rows))
    cases = (("relabeled_cash_as_e", relabeled), ("same_missing_initial_orders", empty_orders))
    walker = adapter.bridge().walker()
    initial = baseline.rows[0]["request"]["account"]
    results = {}
    for name, (left, right) in cases:
        for rows, tip in (left, right):
            structural = walker.verify_journal("E", baseline.source.windows, rows, tip)
            assert structural["status"] == structural["walk_status"] == "OK"
            assert structural["decisions"] + structural["transitions"] == 264
        audit = journal._verify_two_bound(baseline.pins, "E", baseline.source.windows, *left, *right)
        assert audit["status"] == "STOP" and audit["common_records"] == 0 and audit["account"] == initial
        assert all(path["accepted"] == 0 for path in audit["paths"].values())
        left_rows, left_tip = left
        first_packet = left_rows[0]["packet"]
        results[name] = {**audit, "matching_resealed_tips": left_tip == right[1],
                         "initial_orders": len(first_packet["orders"]),
                         "positive_initial_targets": sum(target["shares"] > 0 for target in first_packet["targets"].values()),
                         "structural_records_per_copy": 264}
    return results


def negative_checks(current, repeated):
    results = {}
    for f, status in (("future_price", "STOP"), ("changed_mark", "STOP"), ("extra_pair", "STOP"), ("changed_confirmation", "STOP"),
                      ("missing_pair", "UNKNOWN"), ("missing_original", "UNKNOWN"), ("declined_price", "UNKNOWN")):
        answer, fault = experiment.execute("E", f)
        assert answer["status"] == status
        prefix = fault.rows[:-1]
        assert fault.rows[-1]["kind"] == "stop" and prefix == current["E"].rows[:len(prefix)]
        results[f] = {**answer, "unchanged_records": len(prefix), "last_callback": fault.calls[-1]}

    nominal, zero = current["C"], repeated["C"]
    removed_pair = []
    for fixture in (nominal, zero):
        edited = deepcopy(fixture.rows)
        special = experiment.session(edited, fixture.first)
        special["response"]["source"][2] = None
        special["response"].pop("joint")
        rows, tip = experiment.reseal(edited)
        structural = adapter.bridge().walker().verify_journal("C", fixture.source.windows, rows, tip)
        assert structural["status"] == structural["walk_status"] == "OK"
        removed_pair.append((rows, tip))
    audit = journal._verify_two_bound(nominal.pins, "C", nominal.source.windows,
                                      *removed_pair[0], *removed_pair[1])
    assert audit["status"] == "UNKNOWN" and audit["last_common"] == "2020-01-07"
    results["same_missing_joint"] = {**audit, "matching_resealed_tips": removed_pair[0][1] == removed_pair[1][1]}

    edited = [r for r in nominal.rows if (r["kind"], r["date"]) != ("session", nominal.first)]
    rows, tip = experiment.reseal(edited)
    audit = journal._verify_two_bound(nominal.pins, "C", nominal.source.windows, rows, tip, deepcopy(rows), tip)
    assert audit["status"] == "STOP" and audit["last_common"] == "2020-01-07"
    results["same_missing_session"] = {**audit, "matching_resealed_tips": True}

    stopped, declined = experiment.execute("E", "declined_price")
    assert stopped["status"] == "UNKNOWN"
    for name, edited, status in (
        ("hidden_refusal", declined.rows[:-1], "UNKNOWN"),
        ("continued_after_refusal", [*declined.rows, experiment.session(current["E"].rows, declined.first)], "STOP"),
    ):
        rows, tip = experiment.reseal(edited)
        audit = journal._verify_two_bound(declined.pins, "E", declined.source.windows, rows, tip, deepcopy(rows), tip)
        assert audit["status"] == status and audit["last_common"] == "2020-01-07"
        results[name] = {**audit, "matching_resealed_tips": True}
    results.update(initial_decision_checks(current, repeated))
    return results


def synthetic(out):
    statements, receipts, years = {}, {}, {}
    main_rows, payments = {}, {}
    nominal, zero = {}, {}
    repeat_differences = {}
    for model in MODELS:
        first, nominal[model] = experiment.execute(model)
        second, zero[model] = experiment.execute(model)
        a, b = nominal[model], zero[model]
        write_journal(out / f"journal_{model}.jsonl", a.rows)
        statements[model] = first
        receipts[model] = journal._verify_two_bound(a.pins, model, a.source.windows,
                                                     a.rows, first["journal_sha256"], b.rows, second["journal_sha256"])
        if receipts[model]["status"] != "OK":
            return {"status": receipts[model]["status"], "issues": receipts[model]["issues"], "audit": receipts}
        assert first["status"] == second["status"] == "OK" and len(first["dependencies"]) == 3
        main_rows[model] = list(report.reconciliations(a.rows))
        repeat_differences[model] = report.differences(main_rows[model], list(report.reconciliations(b.rows)))
        years[model] = report.year(main_rows[model])
        payments[model] = report.payments(a.rows)
    between = report.differences(main_rows["E"], main_rows["C"])
    write_csv(out / "reconciliation.csv", main_rows["C"] + main_rows["E"])
    write_csv(out / "payments.csv", payments["C"] + payments["E"])
    write_json(out / "synthetic_summary.json", {"years": years, "E_minus_C": between, "between_copies": repeat_differences,
                                                 "audit": receipts, "accounts": statements})
    write_json(out / "diagnostics.json", negative_checks(nominal, zero))
    (out / "section.md").write_text(report.chapter(years, between, payments["E"]), encoding="utf-8")
    return {"status": "OK", "models": list(MODELS), "synthetic_copies_per_model": 2,
            "synthetic_signals_per_copy": 12, "synthetic_sessions_per_copy": 252}


def run(root, out):
    pins, issue = verify_inputs(root)
    out.mkdir(parents=True, exist_ok=False)
    status = {
        "base_sha": BASE, "sources_sha256": pins, "market_status": "NOT_GRANTED",
        "market_E_C": "UNKNOWN", "market_risk": "UNKNOWN", "market_drives": 0, "market_decisions": 0,
    }
    if issue:
        status.update(status=issue["status"], issues=[issue])
    else:
        try:
            market_checks = check_market_inputs()
            write_csv(out / "input_check.csv", market_checks)
            status.update(market_signals_checked=sum(r["kind"] == "signal" for r in market_checks),
                          market_sessions_checked=sum(r["kind"] == "session" for r in market_checks),
                          market_pair_checks=sum(bool(r["pair_sha256"]) for r in market_checks))
            status.update(synthetic(out))
        except adapter.legacy().Rejected as error:
            status.update(error.answer)
    write_json(out / "status.json", status)
    pins = "".join(f"{digest(path)}  {path.name}\n" for path in sorted(out.iterdir()))
    (out / "output.sha256").write_text(pins, encoding="utf-8")
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT_DIRECTORY")
    state = run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(state["status"], "SYNTHETIC_ONLY", state["market_status"])
    raise SystemExit(0 if state["status"] == "OK" else 1)
