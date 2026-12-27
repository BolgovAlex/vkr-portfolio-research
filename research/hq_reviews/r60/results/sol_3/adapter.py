"""Изолированная проверка кандидата на номинальный дивиденд R60"""

import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from re import fullmatch

END = "2020-12-30"
SCOPE = "SYNTHETIC_ONLY"
SCHEMA = "R60_DIVIDEND_V1"
D20_FIELDS = {
    "identity": ("security_id", "symbol", "class", "identity_status", "identity_source", "class_evidence"),
    "ex": ("ex_date", "ex_scope", "ex_source", "ex_locator"),
    "nominal_amount": ("currency", "gross_per_historical_share", "terms_source", "terms_status", "terms_locator"),
    "plan": ("scheduled_pay_date", "scheduled_pay_qualifier"),
    "publication": ("document_publication_date", "document_publication_time", "document_publication_timezone"),
    "provider_check": ("provider_raw_usd", "provider_legacy_nominal_usd"),
    "broker_evidence": ("account_holding_before_ex", "account_gross_amount", "account_credit_date_time",
                        "account_credit_scope", "account_credit_source", "account_credit_basis",
                        "withholding_and_currency_conversion", "available_date_time", "available_timezone",
                        "available_amount", "available_currency"),
}
REQUIRED_FIELDS = tuple(field for group in ("identity", "ex", "nominal_amount", "plan") for field in D20_FIELDS[group])
MICRO = 1_000_000


class Refusal(ValueError):
    def __init__(self, status, key, reason, missing=()):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.issue = {"key": key, "reason": reason}
        self.missing = list(missing)


def require(condition, key, reason, status="STOP", missing=()):
    if not condition:
        raise Refusal(status, key, reason, missing)


def iso(value, key):
    try:
        canonical = date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as err:
        raise Refusal("STOP", key, "INVALID_DATE") from err
    require(canonical == value, key, "INVALID_DATE")
    return value


def sha256_row(row):
    return hashlib.sha256(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def hash_ok(value):
    return isinstance(value, str) and fullmatch(r"[0-9a-f]{64}", value) is not None


def decimal_amount(value, key):
    require(isinstance(value, str), key, "EXPECTED_EXACT_DECIMAL_TEXT")
    try:
        amount = Decimal(value)
    except InvalidOperation as err:
        raise Refusal("STOP", key, "INVALID_DECIMAL_AMOUNT") from err
    require(amount.is_finite() and amount >= 0, key, "INVALID_DECIMAL_AMOUNT")
    return Fraction(amount)


def check_provider(row, evidence, amount, key):
    legacy = row.get("provider_legacy_nominal_usd")
    if legacy not in (None, ""):
        require(decimal_amount(legacy, key) == amount, key, "LEGACY_NOMINAL_MISMATCH")
    raw = row.get("provider_raw_usd")
    if raw in (None, ""):
        return
    basis = evidence.get("provider_basis")
    require(isinstance(basis, dict), key, "MISSING_PROVIDER_BASIS", "UNKNOWN", ("provider_basis",))
    kind = basis.get("raw_basis")
    require(kind in ("HISTORICAL", "ADJUSTED") and nonempty(basis.get("basis_evidence")),
            key, "UNPROVED_PROVIDER_BASIS")
    top, bottom = basis.get("raw_to_historical_numerator"), basis.get("raw_to_historical_denominator")
    require(type(top) is int and type(bottom) is int and top > 0 and bottom > 0, key, "INVALID_BASIS_MULTIPLIER")
    multiplier = Fraction(top, bottom)
    require(kind != "HISTORICAL" or multiplier == 1, key, "ALREADY_HISTORICAL_RESCALING")
    require(decimal_amount(raw, key) * multiplier == amount, key, "RAW_TO_HISTORICAL_MISMATCH")


def market_refusal(original, evidence, key):
    if original.get("event_type") == "splits" or original.get("basis_failure") == "True":
        return dict(status="STOP", issues=[dict(key=key, reason="UNRESOLVED_ACTION_STRUCTURE")],
                    missing_fields=["action_class", "effective_date_confirmation", "pre_and_post_position_and_price_bases",
                                    "all_share_and_cash_components", "fraction_and_delivery_terms_if_applicable"],
                    actual_payment="UNKNOWN", actual_spendability="UNKNOWN")
    locator = evidence.get("locator")
    offer = None
    if locator is not None:
        require(isinstance(locator, dict) and locator.get("source") == "D20" and locator.get("match") == "ID_DATE"
                and locator.get("source_status") == "LOCATOR_ONLY" and locator.get("admission") == "NOT_GRANTED"
                and (locator.get("expected_id"), locator.get("symbol"), locator.get("ex")) ==
                (original["security_id"], original.get("source_symbol"), original["date"])
                and hash_ok(locator.get("row_sha256")) and type(locator.get("row_number")) is int and locator["row_number"] > 0,
                key, "LOCATOR_IDENTITY_OR_VERSION_CONFLICT")
        candidates = locator.get("candidates")
        require(isinstance(candidates, dict), key, "INVALID_LOCATOR_CANDIDATES")
        offer = iso(candidates.get("scheduled_pay_date"), key)
        require(offer >= original["date"], key, "PLAN_BEFORE_EX")
    matched = {"security_id", "symbol", "ex_date"} if locator is not None else set()
    missing = [field for field in REQUIRED_FIELDS if field not in matched]
    return dict(status="STOP", issues=[dict(key=key, reason="SOURCE_ADMISSION_REQUIRED" if locator else "UNRESOLVED_DIVIDEND_TERMS")],
                missing_fields=missing, locator_plan=offer, locator_status="LOCATOR_ONLY" if locator else "UNKNOWN",
                identified_reference_fields=sorted(matched | {"scheduled_pay_date"}) if locator else [],
                admitted_amount_per_share="UNKNOWN", admitted_pay_plan="UNKNOWN",
                actual_payment="UNKNOWN", actual_spendability="UNKNOWN")


def synthetic_candidate(original, evidence, key):
    require(evidence.get("scope") == SCOPE and evidence.get("schema") == SCHEMA, key, "WRONG_PROOF_SCOPE_OR_VERSION")
    require(original.get("event_type") == "dividends" and original.get("basis_failure") == "False"
            and original.get("usability") == "STOP", key, "WRONG_ORIGINAL_ACTION_OR_BASIS")
    row, pin = evidence.get("row"), evidence.get("pin")
    require(isinstance(row, dict) and isinstance(pin, dict), key, "MISSING_ROW_OR_PIN", "UNKNOWN", ("row", "pin"))
    require(pin.get("source") == "SYNTHETIC_D20" and nonempty(pin.get("version")) and hash_ok(pin.get("source_sha256"))
            and type(pin.get("row_number")) is int and pin["row_number"] > 0, key, "INVALID_SYNTHETIC_SOURCE_PIN")
    require(pin.get("row_sha256") == sha256_row(row), key, "SOURCE_ROW_HASH_MISMATCH")
    missing = [field for field in (*REQUIRED_FIELDS, "document_publication_date") if not nonempty(row.get(field))]
    require(not missing, key, "DIVIDEND_PROOF_FIELDS_MISSING", "UNKNOWN", missing)
    require((row["security_id"], row["symbol"], row["ex_date"]) ==
            (original["security_id"], original.get("source_symbol"), original["date"]), key, "WRONG_ISSUE_OR_EX_DATE")
    cls = original.get("v1_security_id")
    require(nonempty(cls) and cls.startswith("SYNTH.") and evidence.get("r25_class_id") == cls
            and row["class"] == "COMMON" and cls.endswith(".COMMON"), key, "WRONG_SECURITY_CLASS")
    require(row["identity_status"] == row["terms_status"] == "VERIFIED_SYNTHETIC"
            and row["ex_scope"] == "US_NOMINAL_CLASS" and row["scheduled_pay_qualifier"] == "PLANNED",
            key, "WRONG_IDENTITY_TERMS_OR_DATE_SCOPE")
    require(row["currency"] == "USD" and evidence.get("amount_basis") == "R25_NOMINAL_EX_SHARE",
            key, "WRONG_CURRENCY_OR_SHARE_BASIS")
    published = iso(row["document_publication_date"], key)
    require(published <= iso(evidence.get("as_of"), key), key, "PROOF_NOT_AVAILABLE_AS_OF")
    plan = iso(row["scheduled_pay_date"], key)
    require(plan >= original["date"], key, "PLAN_BEFORE_EX")
    amount = decimal_amount(row["gross_per_historical_share"], key)
    micro = amount * MICRO
    require(micro.denominator == 1, key, "SUB_MICRO_DIVIDEND_AMOUNT")
    check_provider(row, evidence, amount, key)
    nominal = f"{micro.numerator // MICRO}.{micro.numerator % MICRO:06d}".rstrip("0").rstrip(".")
    candidate = dict(original, cash_per_share_usd=nominal, source_cash_usd=nominal, scheduled_date=plan,
                     source_status="cash_amount_and_payable_supported", cash_failure="False", usability="CONDITIONAL",
                     cash_source_grade=SCOPE, event_evidence=pin["row_sha256"], pay_after_year="1" if plan > END else "0",
                     actual_payment="UNKNOWN", cash_available="UNKNOWN")
    return dict(status="OK", scope=SCOPE, candidate=candidate, amount_micro_per_historical_share=micro.numerator,
                published_by_ex=published <= original["date"], actual_payment="UNKNOWN", actual_spendability="UNKNOWN")


def process(request):
    """Выпускает предлагаемую строку только для вымышленного выпуска"""
    try:
        require(isinstance(request, dict) and request.get("op") == "dividend", "op", "EXPECTED_DIVIDEND")
        day, sid = request.get("date"), request.get("security_id")
        key = f"{day}/{sid}"
        iso(day, key)
        require(nonempty(sid), key, "MISSING_SECURITY_ID")
        original, evidence = request.get("original"), request.get("evidence")
        require(isinstance(original, dict) and isinstance(evidence, dict), key, "MISSING_ORIGINAL_OR_EVIDENCE")
        require((original.get("date"), original.get("security_id")) == (day, sid), key, "ORIGINAL_KEY_MISMATCH")
        signal = iso(original.get("signal"), key)
        require(signal < day, key, "INVALID_WINDOW")
        key = f"{signal}/{key}"
        if not sid.startswith("SYNTH."):
            return market_refusal(original, evidence, key)
        return synthetic_candidate(original, evidence, key)
    except Refusal as err:
        return dict(status=err.status, issues=[err.issue], missing_fields=err.missing)
