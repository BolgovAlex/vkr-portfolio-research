"""Изолированные проверки передачи в права и приема новых доказательств"""

from copy import deepcopy

from adapter import digest, process, require
from evidence import REGISTER_SHA256, SCHEMA, USD_MICRO, validate_evidence
from registry import request_for

FE = "CUSIP.337932107"
PFE = "CUSIP.717081103"
MRK = "CUSIP.58933Y105"
MDLZ = "CUSIP.609207105"


def call_rights(registry, path, day, handler, stock=None, open_rights=()):
    stock = stock or {}
    prior_index = registry.days.index(day) - 1
    source = request_for(registry, path, day)
    actions = process(source)["actions"]
    account = dict(
        model="H", date=registry.days[prior_index] if prior_index >= 0 else source["signal"],
        cash_micro=100_000_000_000, unsettled=[], rights=list(open_rights), stock=stock,
        marks_cents={sid: 100 for sid in stock},
        nav_micro=100_000_000_000 + sum(stock.values()) * 1_000_000 + sum(r["amount_micro"] for r in open_rights),
    )
    return handler(dict(op="rights", model="H", date=day, signal=source["signal"], days=registry.days,
                        account=account, **actions))


def compatibility(registry, path, handler):
    empty = call_rights(registry, path, "2020-01-03", handler)
    require(empty["status"] == "OK" and empty["earned"] == empty["paid"] == [], "2020-01-03", "ZERO_COVERAGE_COMPATIBILITY")
    mrk = call_rights(registry, path, "2020-06-12", handler, {MRK: 1})
    require(mrk["status"] == "STOP" and mrk["issues"][0]["key"] == f"2020-06-12/{MRK}", MRK, "CASH_EVENT_COMPATIBILITY")
    prior = dict(security_id=PFE, origin="2020-11-05", planned="2020-12-01", amount_micro=380_000)
    no_position = call_rights(registry, path, "2020-11-17", handler, open_rights=[prior])
    held = call_rights(registry, path, "2020-11-17", handler, stock={PFE: 1}, open_rights=[prior])
    require(no_position["status"] == "OK" and prior in no_position["rights"] and no_position["paid_micro"] == 0
            and any(row["key"] == f"2020-11-17/{PFE}" for row in no_position["diagnostics"])
            and held["status"] == "STOP" and held["issues"][0]["reason"] == "UNRESOLVED_BASIS", PFE, "BASIS_COMPATIBILITY")
    no_new_event = call_rights(registry, path, "2020-12-01", handler, open_rights=[prior])
    require(no_new_event["status"] == "OK" and prior in no_new_event["paid"] and no_new_event["paid_micro"] == 380_000,
            PFE, "ACTIVE_CLAIM_SURVIVES_LACK_OF_STOCK")
    fe = dict(security_id=FE, origin="2020-02-06", planned="2020-03-01", amount_micro=390_000)
    weekend = call_rights(registry, path, "2020-03-02", handler, open_rights=[fe])
    require(weekend["status"] == "OK" and weekend["paid"] == [fe] and weekend["actual_payment_date"] == "UNKNOWN",
            FE, "PLAN_CLOSE_COMPATIBILITY")
    tail = call_rights(registry, path, "2020-12-30", handler, {MDLZ: 1})
    md = dict(security_id=MDLZ, origin="2020-12-30", planned="2021-01-14", amount_micro=315_000)
    require(tail["status"] == "OK" and md in tail["rights"] and tail["paid"] == [], MDLZ, "YEAR_EDGE_COMPATIBILITY")
    return dict(
        scope="ISOLATED_SYNTHETIC_ACCOUNTS", path=path, empty_day=empty, cash_gap_if_held=mrk,
        pfe_no_position_with_existing_right=no_position, pfe_if_held=held,
        pfe_payment_after_exit=no_new_event, fe_non_session_plan=weekend, year_edge=tail,
    )


def evidence_example(request, sid, kind, terms):
    prepared = process(request)
    event = next(row for row in prepared["actions"]["events"] if row["security_id"] == sid)
    known = "2020-12-31"
    version = "SYNTHETIC_FIXTURE_1"
    return dict(
        schema=SCHEMA, register_sha256=REGISTER_SHA256, slice_sha256=prepared["slice_sha256"],
        key=dict(signal=event["signal"], date=event["date"], security_id=sid, class_id=event["v1_security_id"]),
        source=dict(document_id="SYNTHETIC_DOCUMENT", version=version,
                    sha256=digest([version, kind, event["date"], terms]), published=known, received=known),
        kind=kind, terms=terms,
    )


def proof_examples(registry, path):
    dividend_request = request_for(registry, path, "2020-06-12")
    basis_request = request_for(registry, path, "2020-11-17")
    amount = dict(basis="NOMINAL_PRETRADE_SHARES", amount=dict(unit=USD_MICRO, value=250_000))
    plan_only = dict(basis="NOMINAL_PRETRADE_SHARES", scheduled_date="2020-07-01")
    split = dict(classification="SPLIT", effective_date="2020-11-17", before_basis="SYNTH_BEFORE", after_basis="SYNTH_AFTER",
                 components=[dict(kind="RETAINED", security_id=PFE, class_id="US.CIK0000078003.COMMON", numerator=2, denominator=1)])
    cases = (
        ("AMOUNT_ONLY", dividend_request, MRK, "CASH_DIVIDEND", amount, 4),
        ("PLAN_ONLY", dividend_request, MRK, "CASH_DIVIDEND", plan_only, 4),
        ("AMOUNT_AND_PLAN", dividend_request, MRK, "CASH_DIVIDEND", dict(**amount, scheduled_date="2020-07-01"), 4),
        ("BASIS_CANDIDATE", basis_request, PFE, "BASIS_CHANGE", split, 1),
    )
    results = []
    for name, request, sid, kind, terms, shares in cases:
        evidence = evidence_example(request, sid, kind, terms)
        expected = process(request)["slice_sha256"]
        before = deepcopy(request)
        trusted_document = {name: evidence["source"][name] for name in ("document_id", "version", "sha256")}
        response = validate_evidence(request, expected, evidence, "2020-12-31", shares, trusted_document=trusted_document)
        require(response["status"] == "OK" and before == request, name, "ISOLATED_PROOF_EXAMPLE_FAILED")
        results.append(dict(name=name, signal=request["signal"], date=request["date"], path=path,
                            trusted_slice_sha256=expected, as_of="2020-12-31", shares_before=shares,
                            trusted_document=trusted_document, evidence=evidence, response=response))
    require(results[0]["response"]["nav_right_micro"] == 1_000_000
            and results[0]["response"]["cash_recognized_from_claim_micro"] == 0
            and results[0]["response"]["missing_fields"] == ["scheduled_date"], "AMOUNT_ONLY", "NAV_AND_CASH_CONFUSED")
    return dict(scope="SYNTHETIC_PROOF_ONLY", register_mutations=0, cases=results)
