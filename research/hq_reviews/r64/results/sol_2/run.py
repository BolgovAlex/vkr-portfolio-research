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
import report


BASE = "2e694e492278696b17703e91caca26b151fa272e"
HERE = Path(__file__).resolve().parent
INPUTS = HERE / "inputs.sha256"
SCENARIOS = ("source_release", "returned_release", "missing_mark", "mandatory_exit", "double_payment")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    verified = {}
    for line in INPUTS.read_text(encoding="utf-8").splitlines():
        expected, path = line.split(maxsplit=1)
        try:
            actual = digest(root / path)
        except FileNotFoundError:
            return verified, adapter.refusal("UNKNOWN", path, "Отсутствует закрепленный вход")
        if actual != expected:
            return verified, adapter.refusal("STOP", path, "Не совпадает SHA-256 закрепленного входа")
        verified[path] = actual
    return verified, None


def advance_request(row, days):
    response = row["response"]
    return {**deepcopy(row["request"]), "op": "advance", "days": list(days),
            "income": deepcopy(response["income"]), "market": deepcopy(response["market"])}


def invalid_examples(standard, cash):
    records = {}
    foreign = experiment.record(cash, "decision", cash.second)["request"]["account"]
    for scenario in (*SCENARIOS, "foreign_book"):
        if scenario == "foreign_book":
            result, fixture = experiment.execute("E", foreign_account=foreign)
        else:
            result, fixture = experiment.execute("E", fault=scenario)
        assert result["status"] == ("UNKNOWN" if scenario == "missing_mark" else "STOP")
        records[scenario] = {**result, "last_call": list(fixture.calls[-1]), "phase": fixture.log[-1]["phase"]}

    sale = experiment.record(standard, "session", standard.sale_day)
    settlement = next(x["release"] for x in sale["response"]["market"]["fills"] if x["filled"] < 0)
    released_session = experiment.record(standard, "session", settlement)
    replay_request = advance_request(released_session, standard.days)
    unspent = deepcopy(replay_request)
    unspent["account"]["unsettled"].append(deepcopy(unspent["account"]["unsettled"][0]))
    replay_request["account"] = deepcopy(released_session["response"]["advance"]["account"])
    for name, request in (("repeated_completed_day", replay_request), ("duplicate_sale_credit", unspent)):
        rejected = adapter.process(request)
        assert rejected["status"] == "STOP"
        records[name] = {**rejected, "last_common": released_session["date"] if name == "repeated_completed_day"
                         else released_session["request"]["account"]["date"],
                         "account": released_session["response"]["advance"]["account"] if name == "repeated_completed_day"
                         else released_session["request"]["account"]}
    return records


def prefix_report(standard):
    prefix, isolated = experiment.execute("E", prefix=standard.example.windows[:4])
    changed, later = experiment.execute("E", fault="future_price")
    assert prefix["status"] == changed["status"] == "OK"
    count = len(isolated.log)
    assert count == 87 and isolated.log == standard.log[:count] == later.log[:count]
    changed_date = standard.example.windows[4]["days"][0]
    a = experiment.record(standard, "session", changed_date)
    b = experiment.record(later, "session", changed_date)
    assert a["sha256"] != b["sha256"]
    assert a["request"] == b["request"]
    return {
        "status": "OK", "closed_prefix": prefix, "identical_records": count,
        "last_input_access": max(d for _, d in isolated.calls),
        "mutated_price_key": f"{changed_date}/SYN.000",
        "original_close_cents": a["response"]["market"]["prices_cents"]["SYN.000"],
        "changed_close_cents": b["response"]["market"]["prices_cents"]["SYN.000"],
        "changed_day_nav_micro": b["response"]["advance"]["account"]["nav_micro"],
        "original_day_nav_micro": a["response"]["advance"]["account"]["nav_micro"],
        "original_changed_day_sha256": a["sha256"], "changed_day_sha256": b["sha256"],
    }


def calculate():
    controls, fixtures, windows = [], {}, []
    for profile in experiment.PROFILES:
        for model in adapter.BOOKS:
            final, fixture = experiment.execute(model, profile)
            assert final["status"] == "OK" and (final["decisions"], final["transitions"]) == (12, 252)
            windows.extend(report.window_report(fixture))
            fixtures[model, profile] = fixture
            pending = final["account"]["unsettled"]
            unavailable = [[r["security_id"], r["origin"]] for r in pending if r["release"] is None]
            controls.append({
                "calendar": profile, "extra_sessions": experiment.PROFILES[profile], **final,
                "closing_balances_micro": report.parts(final["account"]),
                "unsettled_release_unknown": unavailable,
            })
    standard, delayed = (fixtures["E", key] for key in experiment.PROFILES)
    prices = {sid: standard.example.price(sid, standard.days[-1]) for sid in adapter.practice().IDS}
    assert prices == {sid: delayed.example.price(sid, delayed.days[-1]) for sid in prices}
    deltas = list(report.comparison(windows))
    for row in windows:
        if row["model"] == "C":
            assert row["end_cash_micro"] == row["end_nav_micro"] == 100_000 * report.USD
            assert all(row[k + "_micro"] == 0 for k in report.FLOWS)
    exposure = report.exposures(standard, delayed)
    thesis = report.section(windows, deltas, exposure, controls)
    diagnostics = invalid_examples(standard, fixtures["C", "standard"])
    diagnostics["closed_prefix"] = prefix_report(standard)
    return {"controls": controls, "terminal_prices_cents": prices}, windows, deltas, exposure, thesis, diagnostics


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out):
    inputs, issue = verify_inputs(root)
    status = {
        "base_sha": BASE, "scope": experiment.SCOPE, "strict": "STOP",
        "market_E_C": "UNKNOWN", "annual_slots": {"status": "NOT_GRANTED", "count": 72},
        "market_runs": 0, "optimizer_runs": 0, "inputs_sha256": inputs,
    }
    out.mkdir(parents=True, exist_ok=False)
    if issue:
        status.update(issue)
    else:
        controls, windows, deltas, exposure, thesis, diagnostics = calculate()
        write_json(out / "controls.json", controls)
        write_json(out / "diagnostics.json", diagnostics)
        write_csv(out / "windows.csv", windows)
        write_csv(out / "comparison.csv", deltas)
        write_csv(out / "exposure.csv", exposure)
        (out / "section.md").write_text(thesis, encoding="utf-8")
        status.update(status="OK", completed_controls=4, window_rows=len(windows), comparison_rows=len(deltas))
    write_json(out / "status.json", status)
    pins = "".join(f"{digest(path)}  {path.name}\n" for path in sorted(out.iterdir()))
    (out / "output.sha256").write_text(pins, encoding="utf-8")
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT_DIRECTORY")
    state = run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(state["status"], experiment.SCOPE)
    raise SystemExit(0 if state["status"] == "OK" else 1)
