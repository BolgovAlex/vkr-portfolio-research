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


BASE = "55c46ddf45a8c58dd33cad91bcb1a2587fcdd8b1"
HERE = Path(__file__).resolve().parent
MODELS = ("C", "E")
FAULTS = ("drop_pair", "change_pair", "change_original", "confirm_quantity", "decline_actions",
          "decline_prices", "extra_change", "mutate_preparation", "save_error", *experiment.SLICE_FAULTS,
          *experiment.SOURCE_PRICE_FAULTS)
UNKNOWN_FAULTS = {"decline_actions", "decline_prices", "missing_event", "missing_price",
                  *experiment.SOURCE_PRICE_ABSENCE}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    pinned = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        try:
            actual = digest(root / file)
        except FileNotFoundError:
            return pinned, {"status": "UNKNOWN", "issues": [{"key": file, "reason": "Отсутствует закрепленный вход"}]}
        if actual != expected:
            return pinned, {"status": "STOP", "issues": [{"key": file, "reason": "Не совпадает SHA-256 входа"}]}
        pinned[file] = actual
    return pinned, None


def check_future(base):
    cutoff = base.example.windows[:5]
    saved, isolated = experiment.execute("E", prefix=cutoff)
    changed, later = experiment.execute("E", fault="future_price")
    assert saved["status"] == changed["status"] == "OK"
    count = len(isolated.rows)
    assert isolated.rows == base.rows[:count] == later.rows[:count]
    original_day = experiment.session(base.rows, later.future)
    changed_day = experiment.session(later.rows, later.future)
    assert original_day["request"] == changed_day["request"]
    a, b = [row["response"]["advance"]["account"]["nav_micro"] for row in (original_day, changed_day)]
    assert a != b
    return {"status": "OK", "cutoff": saved["last_common"], "same_records": count,
            "future_input": later.future + "/SYN.000", "difference_at_close_micro": b - a,
            "original_day_sha256": original_day["sha256"], "changed_day_sha256": changed_day["sha256"]}


def audit_rejections(control, compared):
    outcomes = {}
    for fault in FAULTS:
        result, fixture = experiment.execute("E", fault=fault)
        expected = "UNKNOWN" if fault in UNKNOWN_FAULTS else "STOP"
        assert result["status"] == expected and not result["dependencies"] and result["last_common"] == "2020-01-07"
        outcomes[fault] = {**result, "last_call": fixture.calls[-1], "last_saved_kind": fixture.rows[-1]["kind"]}
    walker = adapter.base().walker()
    trial = control["E"]
    tampered = deepcopy(trial.rows)
    experiment.session(tampered, trial.first)["response"]["joint"]["prices"]["quantity"] += 1
    tampered, forged_tip = journal.rehash(tampered)
    assert walker.verify_journal("E", trial.windows, tampered, forged_tip)["status"] == "OK"
    result = journal.verify_journal("E", trial.windows, tampered, forged_tip)
    assert result["status"] == "STOP" and result["issues"][0]["key"].endswith("/prices/quantity")
    outcomes["forged_confirmation"] = {"status": "STOP", "issues": result["issues"], "last_common": result["last_common"],
                                        "old_verifier": "OK", "resealed_sha256": forged_tip}

    nominal, plain = control["C"], compared["C"]
    omitted = deepcopy(nominal.rows)
    experiment.session(omitted, nominal.first)["response"] = deepcopy(experiment.session(plain.rows, plain.first)["response"])
    omitted, tip = journal.rehash(omitted)
    assert walker.verify_journal("C", nominal.windows, omitted, tip)["status"] == "OK"
    second, second_tip = journal.rehash(omitted)
    assert tip == second_tip and omitted == second
    separately = [journal.verify_journal("C", nominal.windows, rows, pin) for rows, pin in ((omitted, tip), (second, second_tip))]
    assert all(r["status"] == "STOP" and r["issues"][0]["key"] == "journal/C/2020-01-08/joint" for r in separately)
    result = journal.verify_two("C", nominal.windows, omitted, tip, second, second_tip)
    outcomes["same_omitted_event"] = {**result, "old_verifier_both": "OK", "matching_resealed_tips": True,
                                       "status_by_path": [r["status"] for r in separately], "removed": nominal.first}

    missing, short_tip = journal.rehash([r for r in nominal.rows if (r["kind"], r["date"]) != ("session", nominal.first)])
    result = journal.verify_two("C", nominal.windows, missing, short_tip, deepcopy(missing), short_tip)
    assert result["status"] == "STOP"
    outcomes["same_omitted_session"] = {**result, "matching_resealed_tips": True, "removed": nominal.first}
    outcomes["isolated_future"] = check_future(trial)
    return outcomes


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_journal(path, rows):
    canonical = adapter.base().walker().canonical
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for row in rows:
            file.write(canonical(row) + "\n")


def controls(out, state):
    nominal, baseline, summaries = {}, {}, {}
    accounts, old_accounts, events = [], [], []
    for model in MODELS:
        result, fixture = experiment.execute(model)
        nominal[model] = fixture
        write_journal(out / f"journal_{model}.jsonl", fixture.rows)
        state["controls"][model] = result
        if result["status"] != "OK":
            state.update(status=result["status"], issues=result["issues"])
            continue
        assert (result["decisions"], result["transitions"], len(result["dependencies"])) == (12, 252, 3)
        repeat, independent = experiment.execute(model)
        audit = journal.verify_two(model, fixture.windows, fixture.rows, result["journal_sha256"],
                                   independent.rows, repeat["journal_sha256"])
        if audit["status"] != "OK":
            state.update(status=audit["status"], issues=audit["issues"])
            continue
        original, without = experiment.execute(model, baseline=True)
        baseline[model] = without
        original_audit = journal.verify_journal(model, without.windows, without.rows,
                                                original["journal_sha256"], baseline=True)
        if not original_audit.get("complete"):
            state.update(status="STOP", issues=original_audit.get("issues", []))
            continue
        compact = list(report.account_rows(fixture.rows))
        old = list(report.account_rows(without.rows))
        assert len(compact) == len(old) == 253
        if model == "C":
            assert all(row["nav_micro"] == row["cash_micro"] == 100_000_000_000 and
                       row["stock_micro"] == row["rights_micro"] == row["pending_micro"] == 0 for row in compact + old)
        accounts.extend(compact)
        old_accounts.extend(old)
        events.extend(report.event_rows(fixture.rows, fixture.example.days))
        summaries[model] = report.changes(fixture.rows, without.rows)
        state["journal_checks"][model] = {**audit, "baseline_sha256": original_audit["journal_sha256"],
                                          "baseline_transitions": original_audit["transitions"]}
    write_csv(out / "accounts.csv", accounts)
    write_csv(out / "accounts_without_events.csv", old_accounts)
    write_csv(out / "events.csv", events)
    if state["status"] == "OK":
        alternative = report.payment_example(nominal["E"].rows)
        write_json(out / "comparison.json", summaries)
        write_json(out / "payment_example.json", alternative)
        write_json(out / "diagnostics.json", audit_rejections(nominal, baseline))
        (out / "section.md").write_text(report.chapter(summaries, events, alternative), encoding="utf-8")


def run(root, out):
    pins, error = verify_inputs(root)
    out.mkdir(parents=True, exist_ok=False)
    state = {"base_sha": BASE, "scope": "SYNTHETIC_ONLY", "status": "OK", "annual_admission": "NOT_GRANTED",
             "previous_annual_attempt": "STOP", "market_E_C": "UNKNOWN", "annual_risk": "UNKNOWN",
             "market_runs": 0, "optimizer_runs": 0, "inputs_sha256": pins,
             "controls": {}, "journal_checks": {}}
    if error:
        state.update(error)
    else:
        controls(out, state)
    write_json(out / "status.json", state)
    pins = "".join(f"{digest(path)}  {path.name}\n" for path in sorted(out.iterdir()))
    (out / "output.sha256").write_text(pins, encoding="utf-8")
    return state


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT_DIRECTORY")
    state = run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(state["status"], state["scope"])
    raise SystemExit(0 if state["status"] == "OK" else 1)
