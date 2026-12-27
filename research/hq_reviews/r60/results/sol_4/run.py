"""Спорные номинальные цены, проверка кандидата и точные границы исполнения"""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import EvidenceIssue, NOMINAL_BASIS, process, require
from evidence import evidence_tables
from thresholds import threshold_tables


BASE = "420c1d52d0cd59f5416fecd43e2ba38f07df8ae9"
R25 = "research/hq_reviews/r25"
R58 = "research/hq_reviews/r58"
R59 = "research/hq_reviews/r59"
R60 = "research/hq_reviews/r60"
KIT = f"{R60}/kit.sha256"
KIT_SHA = "5adf8404e565e898d5f4661719dd5a2906860c5203a051e88c5cd72f59f376bf"
PREVIOUS_KIT = f"{R59}/kit.sha256"
MANIFEST = f"{R58}/inputs/manifest.csv"
LIMITS = f"{R58}/results/sol_4/output/limits.csv"
GAPS = f"{R58}/results/sol_4/output/gaps.csv"
REACHABILITY = f"{R59}/results/sol_4/output/gap_reachability.csv"
D20 = f"{R60}/references/D20.json"
D21 = f"{R60}/references/D21.json"
R25_FILES = {
    "closes": f"{R25}/results/terra_a/closes.csv",
    "execution": f"{R25}/results/terra_a/execution.csv",
    "marks": f"{R25}/results/sol_1/output/marks.csv",
    "events": f"{R25}/results/terra_b/final/events.csv",
    "settlement": f"{R25}/results/terra_b/final/settlements.csv",
}
DAILY_KEY = ("signal", "date", "security_id")
SIGNAL_KEY = ("signal", "security_id")


def verify(repo, path, digest):
    try:
        payload = (repo / path).read_bytes()
    except OSError as error:
        raise EvidenceIssue("UNKNOWN", path, "PINNED_FILE_MISSING") from error
    require(sha256(payload).hexdigest() == digest, path, "PINNED_HASH_MISMATCH")
    return payload


def parse_pins(payload):
    rows = (line.split(maxsplit=1) for line in payload.decode("utf-8").splitlines())
    return {path: digest for digest, path in rows}


def read_csv(payload):
    return list(csv.DictReader(payload.decode("utf-8").splitlines()))


def pinned_inputs(repo):
    pins = parse_pins(verify(repo, KIT, KIT_SHA))
    versions = {KIT: KIT_SHA}
    payload = {}
    for path in (PREVIOUS_KIT, REACHABILITY, D20, D21):
        require(path in pins, path, "MISSING_R60_PIN")
        versions[path] = pins[path]
        payload[path] = verify(repo, path, pins[path])

    earlier = parse_pins(payload[PREVIOUS_KIT])
    for path in (MANIFEST, LIMITS, GAPS):
        require(path in earlier, path, "MISSING_R59_PIN")
        versions[path] = earlier[path]
        payload[path] = verify(repo, path, earlier[path])

    manifest = {row["path"]: row["sha256"] for row in read_csv(payload[MANIFEST])}
    for path in R25_FILES.values():
        require(path in manifest, path, "MISSING_R25_PIN")
        versions[path] = manifest[path]
        payload[path] = verify(repo, path, manifest[path])
    return payload, versions


def take_rows(payload, source, fields, keys):
    rows = read_csv(payload[R25_FILES[source]])
    return [row for row in rows if tuple(row[field] for field in fields) in keys]


def real_cases(gaps, reachability, closes):
    required = {
        tuple(row[field] for field in DAILY_KEY)
        for row in reachability if row["applicability"] == "NEEDED_IF_HELD"
    }
    by_key = {tuple(row[field] for field in DAILY_KEY): row for row in closes}
    result = []
    for gap in gaps:
        key = tuple(gap[field] for field in DAILY_KEY)
        if key not in required:
            continue
        signal, session, issue = key
        original = by_key.get(key)
        if original is None:
            raise EvidenceIssue("UNKNOWN", "/".join(key), "MISSING_ORIGINAL_CLOSE_ROW")
        response = process({
            "op": "close", "date": session, "security_id": issue, "original": original,
            "evidence": {},
        })
        require(response["status"] in {"STOP", "UNKNOWN"} and "candidate" not in response,
                "/".join(key), "REAL_CANDIDATE_LEAK")
        result.append({"signal": signal, "date": session, "security_id": issue, "response": response})
    require(len(result) == len(required) == 3, "real_cases", "PRICE_FRONTIER_COUNT_CONFLICT")
    return result


def examples():
    date, issue = "2020-05-04", "SYNTHETIC.CLOSE_A"
    key = {"date": date, "security_id": issue}
    original = {
        **key, "signal": "2020-04-30", "source_rows": "1",
        "source_status": "conditional_nominal_vendor_close", "source_close_usd": "42.50",
        "share_factor_from_anchor": "1.0", "cash_failure": "true", "basis_failure": "false",
        "unit": "USD", "unit_evidence": "nominal_close_candidate_usd", "admissible": "UNKNOWN",
        "admissible_close_usd": "", "reason": "CASH_FAILURE",
    }
    quote = {
        **key, "field": "Close", "currency": "USD", "basis": NOMINAL_BASIS, "share_factor": "1",
        "value_usd": "42.50", "source_ref": "fixture/nominal-close",
    }
    cash = {
        **key, "event_type": "dividends", "currency": "USD", "basis": NOMINAL_BASIS,
        "amount_per_share_usd": "0.375", "scheduled_date": "2020-05-11", "source_ref": "fixture/cash-event",
    }
    scope = {"scope": "SYNTHETIC_ONLY"}
    proved = {**scope, "quote": quote, "cash_event": cash}
    cases = (
        ("same_nominal_close_and_cash_proof", original, proved, "OK"),
        ("changed_price_without_cash_proof", original, {**scope, "quote": {**quote, "value_usd": "42.55"}}, "STOP"),
        ("adjusted_basis", original, {**proved, "quote": {**quote, "basis": "ADJUSTED"}}, "STOP"),
        ("wrong_quote_class", original, {**proved, "quote": {**quote, "field": "Open"}}, "STOP"),
        ("missing_original_price", {**original, "source_rows": "0", "source_close_usd": ""}, proved, "UNKNOWN"),
    )
    result = {}
    for name, row, evidence, status in cases:
        request = {"op": "close", **key, "original": row, "evidence": evidence}
        response = process(request)
        require(response["status"] == status, name, "SYNTHETIC_CASE_STATUS_CONFLICT")
        result[name] = {"request": request, "response": response}
    return result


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
        "base_sha": BASE, "scope": "US_2020", "model": "PLAN_CLOSE",
        "annual_slots": "NOT_GRANTED", "annual_result": "UNKNOWN", "strict_2020_03_02": "STOP",
        "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN",
        "optimizer_runs": 0, "new_trading_paths": 0, "market_candidates_admitted": 0,
    }
    try:
        payload, versions = pinned_inputs(repo)
        limits, gaps, reachability = [read_csv(payload[path]) for path in (LIMITS, GAPS, REACHABILITY)]
        full_keys = {tuple(row[field] for field in DAILY_KEY) for row in gaps}
        signal_keys = {tuple(row[field] for field in SIGNAL_KEY) for row in gaps}
        sale_keys = {(row["execution"],) for row in limits}
        require(len(limits) == 490 and len(full_keys) == len(gaps) == len(reachability) == 43,
                "R58/R59", "PINNED_GRID_COUNT_CONFLICT")
        closes = take_rows(payload, "closes", DAILY_KEY, full_keys)
        execution = take_rows(payload, "execution", DAILY_KEY, full_keys)
        marks = take_rows(payload, "marks", SIGNAL_KEY, signal_keys)
        events = take_rows(payload, "events", DAILY_KEY, full_keys)
        settlement = take_rows(payload, "settlement", ("sale_date",), sale_keys)
        settlements = {row["sale_date"]: row for row in settlement}
        require(len(settlements) == len(settlement) == len(sale_keys) == 12,
                "R25/settlement", "EXECUTION_SESSION_SETTLEMENT_KEYS_CONFLICT")
        evidence = evidence_tables(gaps, reachability, closes, execution, marks, events,
                                   json.loads(payload[D20]), json.loads(payload[D21]))
        thresholds = threshold_tables(limits, gaps, reachability, settlements)
        real = real_cases(gaps, reachability, closes)
        synthetic = examples()
    except EvidenceIssue as error:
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

    for name, rows in {**evidence, **thresholds}.items():
        write_csv(output / name, rows)
    manifest_rows = [{"path": path, "sha256": digest} for path, digest in sorted(versions.items())]
    write_csv(output / "input_versions.csv", manifest_rows)
    write_json(output / "candidate_examples.json", synthetic)
    write_json(output / "real_price_gates.json", real)
    write_json(output / "status.json", {
        **status, "analysis": "OK", "windows": len(sale_keys), "signal_issue_keys": len(limits),
        "disputed_price_keys": len(gaps), "conditional_real_price_gates": len(real),
        "synthetic_cases": {name: case["response"]["status"] for name, case in synthetic.items()},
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
