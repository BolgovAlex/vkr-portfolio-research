"""Предложения по трем ценам и статическая карта лимитов США"""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import (
    AUTHORIZATION, FIELDS, MARKET_ASSUMPTIONS, PATHS, SCENARIO, SCOPE, ProposalIssue, fingerprint,
    propose, require, validate_packet,
)
from availability import AvailabilityError, availability_tables
from limit_distances import limit_tables


BASE = "8edb55807aa2eab9f58d904fee6d134ae29f5af6"
HQ = "research/hq_reviews"
R25, R58, R59, R60, R61 = (f"{HQ}/{name}" for name in ("r25", "r58", "r59", "r60", "r61"))
KIT = f"{R61}/kit.sha256"
KIT_SHA = "c5c04a778f848216c60fbe5f6b1944201350c98c01273954c8345c851374f074"
KIT60, KIT59 = f"{R60}/kit.sha256", f"{R59}/kit.sha256"
COMMON = f"{R58}/common.py"
MARKET_HANDLER = f"{R58}/results/sol_4/adapter.py"
MANIFEST = f"{R58}/inputs/manifest.csv"
LIMITS = f"{R58}/results/sol_4/output/limits.csv"
GAP_ROWS = f"{R59}/results/sol_4/output/gap_reachability.csv"
EXIT_TRACE = f"{R59}/results/sol_4/output/exit_trace.csv"
THRESHOLDS = f"{R60}/results/sol_4/output/gap_thresholds.csv"
ASSUMPTIONS = f"{R61}/scenario.json"
EVENTS = f"{R61}/inputs/events.csv"
CLOSES = f"{R25}/results/terra_a/closes.csv"
MARKS = f"{R25}/results/sol_1/output/marks.csv"
EXECUTION = f"{R25}/results/terra_a/execution.csv"
CALENDAR = tuple(f"{R25}/inputs/{name}.csv" for name in ("sessions", "universe", "windows"))
DATE_KEY = ("signal", "date", "security_id")


def verify(repo, path, digest):
    try:
        payload = (repo / path).read_bytes()
    except OSError as error:
        raise ProposalIssue("UNKNOWN", path, "PINNED_FILE_MISSING") from error
    require(sha256(payload).hexdigest() == digest, path, "PINNED_HASH_MISMATCH")
    return payload


def parse_pins(payload):
    rows = (line.split(maxsplit=1) for line in payload.decode("utf-8").splitlines())
    return {path: digest for digest, path in rows}


def read_csv(payload):
    return list(csv.DictReader(payload.decode("utf-8").splitlines()))


def pinned_inputs(repo):
    pins61 = parse_pins(verify(repo, KIT, KIT_SHA))
    versions = {KIT: KIT_SHA}
    payload = {}

    def fetch(pins, *names):
        for name in names:
            require(name in pins, name, "MISSING_PIN")
            digest = pins[name]
            versions[name] = digest
            payload[name] = verify(repo, name, digest)

    fetch(pins61, KIT60, ASSUMPTIONS, EVENTS, THRESHOLDS)
    pins60 = parse_pins(payload[KIT60])
    fetch(pins60, KIT59, GAP_ROWS, EXIT_TRACE)
    pins59 = parse_pins(payload[KIT59])
    fetch(pins59, COMMON, MARKET_HANDLER, MANIFEST, LIMITS)
    manifest = {row["path"]: row["sha256"] for row in read_csv(payload[MANIFEST])}
    fetch(manifest, CLOSES, MARKS, EXECUTION, *CALENDAR)
    return payload, versions


def load_module(repo, name, path):
    spec = importlib.util.spec_from_file_location(name, repo / path)
    if spec is None or spec.loader is None:
        raise ProposalIssue("STOP", path, "IMPORT_UNAVAILABLE")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def price_requests(scenario, event_rows, closes, marks, execution):
    require(scenario["scenario"] == SCENARIO and scenario["authorization"] == AUTHORIZATION,
            "scenario", "SCENARIO_SCOPE_CONFLICT")
    assumed = {tuple(row[field] for field in DATE_KEY): row for row in scenario["rows"]}
    target_set = {tuple(key.split("/")) for key in MARKET_ASSUMPTIONS}
    require(len(scenario["rows"]) == len(assumed) and set(assumed) == target_set,
            "scenario", "SCENARIO_KEYS_CONFLICT")
    originals = {}
    for row in closes:
        key = tuple(row[field] for field in DATE_KEY)
        if key in assumed:
            require(key not in originals, "/".join(key), "DUPLICATE_CLOSE")
            originals[key] = row
    if set(originals) != target_set:
        raise ProposalIssue("UNKNOWN", "closes", "SCENARIO_CLOSE_MISSING")
    execution_keys = {tuple(row[field] for field in DATE_KEY) for row in execution}
    mark_keys = {(row["signal"], row["security_id"]) for row in marks}
    events = {(row["ex"], row["security_id"]): row for row in event_rows}
    require(len(event_rows) == len(events) == 3, EVENTS, "SCENARIO_EVENT_COUNT_CONFLICT")
    for signal, session, issue in sorted(target_set):
        key = signal, session, issue
        evidence = events.get((session, issue))
        assumption = assumed[key]
        require(key not in execution_keys and (session, issue) not in mark_keys,
                "/".join(key), "SCENARIO_OVERLAPS_MARK_OR_EXECUTION")
        if evidence is None:
            raise ProposalIssue("UNKNOWN", "/".join(key), "EVENT_PUBLICATION_MISSING")
        require(
            evidence["symbol"] == assumption["symbol"] and evidence["scheduled_candidate"] == assumption["scheduled"]
            and evidence["source_close_usd"] == assumption["nominal_close_usd"]
            and evidence["close_status"] == "UNKNOWN" and evidence["annual"] == AUTHORIZATION
            and evidence["status"] == "CANDIDATE_ONLY"
            and Decimal(evidence["candidate_100_usd"]) == 100 * Decimal(assumption["historical_share_usd"]),
            "/".join(key), "SCENARIO_PUBLICATION_CONFLICT",
        )
    requests = [
        {"scenario": SCENARIO, "path": path, "signal": signal, "date": session, "security_id": issue,
         "original": originals[signal, session, issue], "assumption": assumed[signal, session, issue]}
        for path in PATHS for signal, session, issue in sorted(target_set)
    ]
    return requests, target_set


def patch_gate_examples(requests):
    incomplete = validate_packet(requests[:-1])
    duplicate = validate_packet(requests + [requests[0]])
    bad = {**requests[0], "assumption": {**requests[0]["assumption"], "scheduled": requests[0]["date"]}}
    mismatch = validate_packet([bad, *requests[1:]])
    require([incomplete["status"], duplicate["status"], mismatch["status"]] == ["UNKNOWN", "STOP", "STOP"],
            "packet", "MISSED_PACKET_GATE")
    return {"missing_path_key": incomplete, "duplicate_path_key": duplicate, "conflicting_terms": mismatch}


def synthetic_valuation(repo):
    signal, day, issue = "2020-04-30", "2020-05-04", "SYNTHETIC.R61_CLOSE"
    key = {"signal": signal, "date": day, "security_id": issue}
    original = {
        **key, "source_rows": "1", "source_status": "conditional_nominal_vendor_close",
        "source_close_usd": "42.50", "share_factor_from_anchor": "1.0", "cash_failure": "true",
        "basis_failure": "false", "unit": "USD", "unit_evidence": "nominal_close_candidate_usd",
        "admissible": "UNKNOWN", "admissible_close_usd": "", "reason": "CASH_FAILURE",
    }
    assumption = {
        **key, "scenario": SCENARIO, "scope": SCOPE, "authorization": AUTHORIZATION,
        "currency": "USD", "security_class": "COMMON", "symbol": "SYN",
        "v1_security_id": issue, "historical_share_usd": "0.375", "scheduled": "2020-05-11",
        "nominal_close_usd": "42.50", "close_sha256": fingerprint(original),
        "event_sha256": fingerprint({"fixture": "dividend", **key}),
        "terms_row_sha256": fingerprint({"fixture": "terms", **key}),
    }
    ask = {**key, "scenario": SCENARIO, "path": "zero", "original": original, "assumption": assumption}
    prepared = propose(ask)
    require(prepared["status"] == "OK", issue, "SYNTHETIC_PROPOSAL_REJECTED")
    valid_fixture = {**original, **prepared["changes"]}
    broken_fixture = {**valid_fixture, "share_factor_from_anchor": "2.0"}
    market = load_module(repo, "r61_pinned_close_handler", MARKET_HANDLER)
    base_request = {
        "op": "close", "signal": signal, "date": day, "model": "H",
        "days": ["2020-05-01", day, "2020-05-05"], "orders": [], "execution": [], "settlement": [],
        "account": {
            "model": "H", "date": "2020-05-01", "cash_micro": 25_000_000, "unsettled": [], "rights": [],
            "stock": {issue: 3}, "marks_cents": {issue: 4100}, "nav_micro": 148_000_000,
        },
    }
    cases = {}
    for label, raw, expected in (
        ("original", original, "UNKNOWN"), ("conditional_copy", valid_fixture, "OK"),
        ("damaged_basis", broken_fixture, "STOP"),
    ):
        request = {**base_request, "closes": [raw]}
        response = market.process(request)
        require(response["status"] == expected, label, "SYNTHETIC_VALUATION_STATUS_CONFLICT")
        if expected == "OK":
            require(response["prices_cents"] == {issue: 4250}, label, "SYNTHETIC_MARK_CONFLICT")
        cases[label] = {"request": request, "response": response}
    return {
        "scope": "SYNTHETIC_ONLY", "proposal": {"request": ask, "response": prepared},
        "valuation": cases,
    }


def unchanged_rows(tapes, prior, versions, proposal_keys):
    results = []
    for path, rows in tapes.items():
        after = fingerprint(rows)
        require(after == prior[path], path, "RAW_SOURCE_ROWS_MUTATED")
        results.append({
            "source": path, "source_sha256": versions[path],
            "canonical_before": prior[path], "canonical_after": after, "rows": len(rows),
            "proposal_keys": len(proposal_keys) if path == CLOSES else 0, "rows_applied": 0,
            "status": "UNCHANGED",
        })
    return results


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(repo, output):
    output.mkdir(parents=True, exist_ok=True)
    status = {
        "base_sha": BASE, "scenario": SCENARIO, "market_input_admission": "NOT_GRANTED",
        "conditional_path_admission": "NOT_GRANTED", "annual_slots": "NOT_GRANTED", "annual_result": "UNKNOWN",
        "strict_2020_03_02": "STOP", "data_status_for_three_keys": "UNKNOWN",
        "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN", "new_trading_paths": 0,
    }
    try:
        payload, versions = pinned_inputs(repo)
        hq_common = load_module(repo, "r61_pinned_calendar", COMMON)
        grid = hq_common.calendar()
        tapes = {path: read_csv(payload[path]) for path in (CLOSES, MARKS, EXECUTION)}
        prior = {path: fingerprint(rows) for path, rows in tapes.items()}
        requests, target_set = price_requests(
            json.loads(payload[ASSUMPTIONS]), read_csv(payload[EVENTS]),
            tapes[CLOSES], tapes[MARKS], tapes[EXECUTION],
        )
        prepared = validate_packet(requests)
        if prepared["status"] != "OK":
            issue = prepared["issues"][0]
            raise ProposalIssue(prepared["status"], issue["key"], issue["reason"])
        for entry in prepared["proposals"]:
            require(entry["proposal"]["changes"].keys() == FIELDS, entry["proposal"]["key"],
                    "PROPOSAL_FIELD_SCOPE_CONFLICT")
        diagnostics = patch_gate_examples(requests)
        synthetic = synthetic_valuation(repo)
        availability = availability_tables(
            grid, tapes[MARKS], tapes[CLOSES], tapes[EXECUTION], read_csv(payload[GAP_ROWS]),
            read_csv(payload[THRESHOLDS]), read_csv(payload[EXIT_TRACE]), target_set,
        )
        limits = limit_tables(read_csv(payload[LIMITS]))
        proofs = unchanged_rows(tapes, prior, versions, target_set)
    except (ProposalIssue, AvailabilityError) as error:
        write_json(output / "status.json", {
            **status, "analysis": error.status, "issues": [{"key": error.key, "reason": error.reason}],
        })
        return 2
    except (OSError, KeyError, ValueError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        write_json(output / "status.json", {
            **status, "analysis": "STOP", "issues": [{"key": "static_inputs", "reason": reason}],
        })
        return 2

    versions_rows = [{"path": path, "sha256": digest} for path, digest in sorted(versions.items())]
    for name, rows in {**availability, **limits, "input_versions.csv": versions_rows, "unchanged_rows.csv": proofs}.items():
        write_csv(output / name, rows)
    write_json(output / "proposal_inputs.json", {"requests": requests})
    write_json(output / "proposals.json", prepared)
    write_json(output / "packet_diagnostics.json", diagnostics)
    write_json(output / "synthetic_valuation.json", synthetic)
    write_json(output / "status.json", {
        **status, "analysis": "OK", "close_proposals": len(prepared["proposals"]), "unique_proposal_keys": len(target_set),
        "rows_applied": 0, "windows": len(grid), "sessions": sum(len(days) for days, _ in grid.values()),
        "closing_keys": len(tapes[CLOSES]), "execution_keys": len(tapes[EXECUTION]),
    })
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
