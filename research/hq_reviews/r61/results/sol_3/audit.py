"""Проверка описи и области возможных изменений без применения к реестру"""

import hashlib
import json
from collections import Counter

from adapter import AUTHORIZATION, CHANGE_FIELDS, PATHS, PINS, SCENARIO, SCOPE, Refusal, canonical_sha256, event_key, propose, require, validate_proposal

R58 = "research/hq_reviews/r58"
R61 = "research/hq_reviews/r61"
EVENT_FILE = "research/hq_reviews/r25/results/terra_b/final/events.csv"
REGISTER_SHA256 = "6e9fca3154ab510416ba3dd5ab7e995b3dbd6296df369f2b0f25403b2adcddc3"


def require_ok(response):
    if response["status"] != "OK":
        issue = response["issues"][0]
        raise Refusal(response["status"], issue["key"], issue["reason"])
    return response


def read_scope(root, common):
    folder = root / R61
    manifest = json.loads((folder / "scenario.json").read_text(encoding="utf-8"))
    terms_bytes = (folder / "terms.json").read_bytes()
    require(manifest["scenario"] == SCENARIO and manifest["authorization"] == AUTHORIZATION
            and manifest["protocol_sha256"] == hashlib.sha256((folder / "SCENARIO.md").read_bytes()).hexdigest()
            and manifest["terms_sha256"] == hashlib.sha256(terms_bytes).hexdigest(), "scenario.json", "SCENARIO_PINS_MISMATCH")
    rows = manifest["rows"]
    scenario = {"/".join(event_key(row)): row for row in rows}
    require(len(rows) == len(scenario) == len(PINS) and scenario.keys() == PINS.keys(), "scenario.json", "SCENARIO_KEYS_MISMATCH")
    terms_rows = json.loads(terms_bytes)
    terms = {(row["ex"], row["security_id"]): row for row in terms_rows}
    require(len(terms_rows) == len(terms) == len(scenario), "terms.json", "TERM_KEYS_MISMATCH")
    entries = common.index(common.read(folder / "inputs/events.csv"), "ex", "security_id")
    require(entries.keys() == terms.keys(), "inputs/events.csv", "TERM_KEYS_MISMATCH")
    grid = common.calendar()
    for key, row in sorted(scenario.items()):
        pin, end = PINS[key]
        signal, day, sid = event_key(row)
        require(signal in grid and day in grid[signal][0] and sid in grid[signal][1] and grid[signal][0][-1] == end,
                key, "SCENARIO_WINDOW_MISMATCH")
        require(canonical_sha256(row) == pin, key, "ASSUMPTION_VERSION_MISMATCH")
        term, entry = terms[day, sid], entries[day, sid]
        require((row["symbol"], row["currency"], row["security_class"], row["historical_share_usd"], row["scheduled"], row["terms_row_sha256"]) ==
                (term["symbol"], term["currency"], term["class"], term["gross_per_historical_share"], term["scheduled_pay_date"], term["row_sha256"])
                and term["admission"] == entry["annual"] == AUTHORIZATION and term["status"] == entry["status"] == "CANDIDATE_ONLY",
                key, "TERMS_REFERENCE_MISMATCH")
        require((row["scheduled"], row["nominal_close_usd"], row["symbol"]) ==
                (entry["scheduled_candidate"], entry["source_close_usd"], entry["symbol"]), key, "ENTRY_REFERENCE_MISMATCH")
    return scenario, terms, grid


def original_events(root, common):
    rows = common.read(root / EVENT_FILE)
    by_key = {"/".join(event_key(row)): row for row in rows}
    require(len(rows) == len(by_key) == 152 and Counter(row["usability"] for row in rows) == {"CONDITIONAL": 138, "STOP": 14},
            EVENT_FILE, "BASE_REGISTER_MISMATCH")
    require(PINS.keys() <= by_key.keys(), EVENT_FILE, "MISSING_PINNED_TARGET")
    return rows, by_key


def proposal_records(path, scenario, terms, originals):
    result = []
    for key, assumption in sorted(scenario.items()):
        original = originals[key]
        signal, day, sid = event_key(assumption)
        request = dict(scenario=SCENARIO, path=path, signal=signal, date=day, security_id=sid,
                       original=original, assumption=assumption)
        term = terms[day, sid]
        response = require_ok(propose(request))
        result.append(dict(
            request=request, response=response, published_terms=term,
            original_dependency=dict(status="STOP", condition="PRETRADE_SHARES_GT_0",
                                     issues=[dict(key=key, reason="UNRESOLVED_DIVIDEND_TERMS")]),
        ))
    return result


def verify_boundary(rows, records, path):
    """Проверяет разрешенный словарь полей и точную привязку, без сборки новых строк рынка"""
    require(path in PATHS, "path", "UNKNOWN_PATH")
    by_key = {"/".join(event_key(row)): row for row in rows}
    require(len(by_key) == len(rows) == 152, EVENT_FILE, "BASE_REGISTER_MISMATCH")
    require(PINS.keys() <= by_key.keys(), EVENT_FILE, "MISSING_PINNED_TARGET")
    before = canonical_sha256(rows)
    require(before == REGISTER_SHA256, EVENT_FILE, "BASE_REGISTER_VERSION_MISMATCH")
    proposed = {}
    for record in records:
        request, response = record["request"], record["response"]
        key = "/".join(event_key(request))
        require(request.get("path") == path, key, "WRONG_PROPOSAL_PATH")
        require(key not in proposed, key, "DUPLICATE_PROPOSAL")
        require_ok(validate_proposal(request, response))
        require(by_key[key] == request["original"], key, "ORIGINAL_DIFFERS_FROM_REGISTER")
        proposed[key] = response["changes"]
    missing = sorted(PINS.keys() - proposed.keys())
    if missing:
        raise Refusal("STOP", missing[0], "MISSING_SCENARIO_PROPOSAL")
    after = canonical_sha256(rows)
    require(before == after, EVENT_FILE, "BASE_REGISTER_CHANGED")
    protected_unknown = Counter()
    scope = []
    for key, original in sorted(by_key.items(), key=lambda item: (item[1]["date"], item[1]["security_id"])):
        change = proposed.get(key, {})
        protected = {k: v for k, v in original.items() if k not in change}
        protected_unknown.update(k for k, v in protected.items() if v == "UNKNOWN")
        scope.append(dict(
            path=path, key=key, signal=original["signal"], date=original["date"], security_id=original["security_id"],
            baseline_usability=original["usability"], baseline_source_status=original["source_status"],
            baseline_row_sha256=canonical_sha256(original), protected_fields=len(protected), protected_sha256=canonical_sha256(protected),
            proposal_fields=" ".join(sorted(change)), proposal_field_count=len(change),
            untouched_unknown_fields=" ".join(sorted(k for k, v in protected.items() if v == "UNKNOWN")),
            baseline_actual_payment=original["actual_payment"], baseline_cash_available=original["cash_available"],
        ))
    stats = dict(
        rows=len(rows), proposal_targets=len(proposed), outside_proposal_scope=len(rows) - len(proposed),
        untouched_dependent_stops=sum(row["baseline_usability"] == "STOP" and row["proposal_field_count"] == 0 for row in scope),
        allowed_proposed_cells=sum(len(fields) for fields in proposed.values()),
        protected_cells=sum(row["protected_fields"] for row in scope),
        protected_unknowns_by_field=dict(protected_unknown),
        baseline_sha256_before=before, baseline_sha256_after=after, market_rows_updated=0,
    )
    require(set().union(*(fields.keys() for fields in proposed.values())) == CHANGE_FIELDS and stats["untouched_dependent_stops"] == 11,
            EVENT_FILE, "UNEXPECTED_PROPOSAL_BOUNDARY")
    return scope, stats
