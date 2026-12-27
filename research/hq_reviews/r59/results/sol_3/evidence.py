"""Изолированная проверка кандидата на дополнение реестра"""

from re import fullmatch

from adapter import END, ActionError, assess_event, iso, prepare, require, row_key

SCHEMA = "R59_ACTION_EVIDENCE_V1"
REGISTER_SHA256 = "1c4354a5dc756bc3ffd093c1dd03cf67be4d31745a3ac142cc2f4fad3ea1e592"
USD_MICRO = "USD_MICRO_PER_SHARE"


def text(value, key, name):
    require(isinstance(value, str) and bool(value.strip()), key, f"MISSING_OR_INVALID/{name}")
    return value


def exact_integer(value, minimum, key, name):
    require(type(value) is int and value >= minimum, key, f"INVALID_INTEGER/{name}")
    return value


def check_source(source, trusted_document, key, as_of):
    require(isinstance(source, dict), key, "INVALID_PROOF_SOURCE")
    require(isinstance(trusted_document, dict), key, "TRUSTED_DOCUMENT_MISSING", "UNKNOWN")
    for name in ("document_id", "version"):
        text(source.get(name), key, name)
    checksum = text(source.get("sha256"), key, "document_sha256")
    require(fullmatch(r"[0-9a-f]{64}", checksum) is not None, key, "INVALID_DOCUMENT_SHA256")
    for name in ("document_id", "version", "sha256"):
        require(trusted_document.get(name) == source[name], key, f"DOCUMENT_PIN_MISMATCH/{name}")
    published = iso(source.get("published"), key)
    received = iso(source.get("received"), key)
    require(published <= received <= as_of, key, "DOCUMENT_NOT_AVAILABLE_AS_OF")
    return received


def usd_amount(amount, key):
    require(isinstance(amount, dict) and amount.get("unit") == USD_MICRO, key, "WRONG_CASH_UNIT")
    return exact_integer(amount.get("value"), 0, key, "amount_micro_per_share")


def dividend(terms, origin, shares, key):
    require(terms.get("basis") == "NOMINAL_PRETRADE_SHARES", key, "WRONG_DIVIDEND_BASIS")
    amount = usd_amount(terms["amount"], key) if "amount" in terms else None
    plan = terms.get("scheduled_date")
    if plan is not None:
        require(iso(plan, key) >= origin, key, "PAY_PLAN_BEFORE_ORIGIN")
    require(amount is not None or plan is not None, key, "DIVIDEND_FIELDS_ABSENT", "UNKNOWN")
    missing = [field for field, value in (("amount", amount), ("scheduled_date", plan)) if value is None]
    return dict(
        facts_ready_for_review=not missing, missing_fields=missing,
        right_micro_per_share=amount, pretrade_shares=shares,
        nav_right_micro=amount * shares if amount is not None and shares is not None else None,
        scheduled_date=plan, plan_after_horizon=plan > END if plan else None,
        cash_recognized_from_claim_micro=0,
    )


def basis_change(terms, target, key):
    origin, sid, class_id = (target[name] for name in ("date", "security_id", "class_id"))
    kind = terms.get("classification")
    require(kind in ("SPLIT", "DISTRIBUTION", "MULTIPLE_ACTIONS"), key, "UNRESOLVED_ACTION_CLASS")
    require(iso(terms.get("effective_date"), key) == origin, key, "BASIS_EFFECTIVE_DATE_DIFFERS")
    before = text(terms.get("before_basis"), key, "before_basis")
    after = text(terms.get("after_basis"), key, "after_basis")
    require(before != after, key, "BASIS_VERSIONS_MUST_DIFFER")
    legs = terms.get("components")
    require(isinstance(legs, list) and legs and all(isinstance(leg, dict) for leg in legs), key, "MISSING_COMPONENTS")
    identities = set()
    retained = []
    for leg in legs:
        leg_kind = leg.get("kind")
        require(leg_kind in ("RETAINED", "DISTRIBUTED", "CASH"), key, "UNRESOLVED_COMPONENT_CLASS")
        if leg_kind == "CASH":
            identity = "CASH", "USD"
            usd_amount(leg.get("amount"), key)
            require(iso(leg.get("scheduled_date"), key) >= origin, key, "COMPONENT_PLAN_BEFORE_ORIGIN")
        else:
            instrument = text(leg.get("security_id"), key, "component_security_id")
            instrument_class = text(leg.get("class_id"), key, "component_class_id")
            identity = leg_kind, instrument, instrument_class
            numerator = exact_integer(leg.get("numerator"), int(leg_kind == "DISTRIBUTED"), key, "share_numerator")
            denominator = exact_integer(leg.get("denominator"), 1, key, "share_denominator")
            if numerator % denominator:
                text(leg.get("fraction_rule"), key, "fraction_rule")
            if leg_kind == "RETAINED":
                require((instrument, instrument_class) == (sid, class_id), key, "WRONG_RETAINED_SECURITY_CLASS")
                retained.append(numerator)
            else:
                require(iso(leg.get("scheduled_date"), key) >= origin, key, "COMPONENT_PLAN_BEFORE_ORIGIN")
        require(identity not in identities, key, "DUPLICATE_COMPONENT")
        identities.add(identity)
    require(len(retained) == 1, key, "MISSING_CONTINUING_POSITION_BASIS")
    if kind == "SPLIT":
        require(len(legs) == 1 and retained[0] > 0, key, "SPLIT_COMPONENT_CONFLICT")
    else:
        require(len(legs) > 1, key, "MISSING_DISTRIBUTION_COMPONENTS")
    return dict(facts_ready_for_review=True, resolved_class_candidate=kind, component_count=len(legs),
                nav_right_micro=None, cash_recognized_from_claim_micro=0,
                position_and_price_basis_review="REQUIRED")


def validate_evidence(action_request, expected_slice_sha256, evidence, as_of, shares_before=None, *, trusted_document):
    """Принимает кандидата на проверку из отдельно закрепленного среза"""
    try:
        prepared = prepare(action_request)
        signal, day = action_request["signal"], action_request["date"]
        key = f"{signal}/{day}/evidence"
        require(prepared["slice_sha256"] == expected_slice_sha256, key, "TRUSTED_SLICE_MISMATCH")
        require(isinstance(evidence, dict) and evidence.get("schema") == SCHEMA, key, "WRONG_PROOF_SCHEMA")
        require(evidence.get("register_sha256") == REGISTER_SHA256, key, "WRONG_REGISTER_VERSION")
        require(evidence.get("slice_sha256") == expected_slice_sha256, key, "WRONG_PROOF_SLICE")
        target = evidence.get("key")
        require(isinstance(target, dict), key, "INVALID_PROOF_KEY")
        sid = text(target.get("security_id"), key, "security_id")
        key = row_key(signal, day, sid)
        require((target.get("signal"), target.get("date")) == (signal, day), key, "WRONG_PROOF_DATE_KEY")
        base = next((row for row in prepared["actions"]["events"] if row["security_id"] == sid), None)
        require(base is not None, key, "TARGET_NOT_REGISTERED", "UNKNOWN")
        require(target.get("class_id") and target["class_id"] == base.get("v1_security_id"), key, "WRONG_SECURITY_CLASS")
        assessment = assess_event(base, key)
        require(assessment.status != "OK", key, "TARGET_ALREADY_SUPPORTED")
        received = check_source(evidence.get("source"), trusted_document, key, iso(as_of, key))
        if shares_before is not None:
            exact_integer(shares_before, 0, key, "pretrade_shares")
        terms = evidence.get("terms")
        require(isinstance(terms, dict), key, "INVALID_PROOF_TERMS")
        kind = "BASIS_CHANGE" if assessment.reason == "UNRESOLVED_BASIS" else "CASH_DIVIDEND"
        require(evidence.get("kind") == kind, key, "WRONG_PROOF_ACTION_CLASS")
        fields = basis_change(terms, target, key) if kind == "BASIS_CHANGE" else dividend(terms, day, shares_before, key)
        return dict(status="OK", key=key, kind=kind, received_by_origin=received <= day,
                    active_register_status=assessment.status, next_gate="NEW_ADMISSION_REQUIRED",
                    actual_payment="UNKNOWN", actual_spendability="UNKNOWN", **fields)
    except ActionError as error:
        return {"status": error.status, "issues": [error.issue]}
