"""Изолированное предложение по дивидендам PLAN_CLOSE_3"""

import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from re import fullmatch

SCENARIO = "PLAN_CLOSE_3"
SCOPE = "SCENARIO_ONLY"
AUTHORIZATION = "NOT_GRANTED"
PATHS = ("nominal", "zero")
END = "2020-12-30"
MICRO = 1_000_000

# Хеш строки допущения связывает все ее поля, в том числе вторую часть по цене
PINS = {
    "2020-05-29/2020-06-12/CUSIP.58933Y105": ("21b28ed03a47e8d6624bcd13b600a1a882986f0bdccdcc4747b524177aab24df", "2020-06-30"),
    "2020-09-30/2020-10-08/CUSIP.00206R102": ("51c758b0f44c480e843e913066e18f5a3ae06244d2fa416e1ebf4034ee00f919", "2020-10-30"),
    "2020-11-30/2020-12-14/CUSIP.58933Y105": ("8abc221ad079e94d260c418a6a7f2c0e126255f15287496c5a5e7bb57682a4b8", "2020-12-30"),
}
CHANGE_FIELDS = frozenset(("cash_per_share_usd", "source_cash_usd", "scheduled_date", "source_status", "cash_failure",
                           "usability", "event_evidence", "pay_after_window", "pay_after_year"))


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.issue = {"key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def canonical_sha256(value):
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def event_key(row):
    return tuple(row.get(field) for field in ("signal", "date", "security_id"))


def iso(value, key):
    try:
        canonical = date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as err:
        raise Refusal("STOP", key, "INVALID_DATE") from err
    require(canonical == value, key, "INVALID_DATE")
    return value


def amount_micro(value, key):
    require(isinstance(value, str), key, "EXPECTED_EXACT_DECIMAL_TEXT")
    try:
        amount = Decimal(value)
    except InvalidOperation as err:
        raise Refusal("STOP", key, "INVALID_CONDITIONAL_AMOUNT") from err
    require(amount.is_finite() and amount > 0, key, "INVALID_CONDITIONAL_AMOUNT")
    numerator, denominator = amount.as_integer_ratio()
    whole, remainder = divmod(numerator * MICRO, denominator)
    require(remainder == 0, key, "SUB_MICRO_CONDITIONAL_AMOUNT")
    return whole


def parsed_request(request):
    require(isinstance(request, dict) and request.get("scenario") == SCENARIO, "scenario", "WRONG_SCENARIO")
    require(request.get("path") in PATHS, "path", "UNKNOWN_PATH")
    signal, day, sid = event_key(request)
    require(isinstance(sid, str) and sid.strip(), "security_id", "MISSING_SECURITY_ID")
    key = f"{signal}/{day}/{sid}"
    require(iso(signal, key) < iso(day, key) <= END, key, "EVENT_OUTSIDE_WINDOW")
    original, assumption = request.get("original"), request.get("assumption")
    require(isinstance(original, dict) and isinstance(assumption, dict), key, "MISSING_EVENT_OR_ASSUMPTION", "UNKNOWN")
    require(event_key(original) == event_key(assumption) == (signal, day, sid), key, "KEY_MISMATCH")
    return key, original, assumption


def draft(key, original, assumption, assumption_pin, window_end):
    try:
        scenario_sha, event_sha = canonical_sha256(assumption), canonical_sha256(original)
    except (ValueError, TypeError) as err:
        raise Refusal("STOP", key, "INVALID_HASH_INPUT") from err
    require(scenario_sha == assumption_pin, key, "ASSUMPTION_VERSION_MISMATCH")
    require(event_sha == assumption.get("event_sha256"), key, "ORIGINAL_VERSION_MISMATCH")
    require(assumption.get("scenario") == SCENARIO and assumption.get("scope") == SCOPE
            and assumption.get("authorization") == AUTHORIZATION, key, "SCENARIO_SCOPE_MISMATCH")
    v1 = assumption.get("v1_security_id")
    require(isinstance(v1, str) and v1.endswith(".COMMON") and v1 == original.get("v1_security_id")
            and assumption.get("symbol") and assumption["symbol"] == original.get("source_symbol")
            and assumption.get("security_class") == "COMMON" and assumption.get("currency") == "USD",
            key, "ISSUE_CLASS_OR_CURRENCY_MISMATCH")
    expected = dict(event_type="dividends", source_status="unresolved_cash_amount_or_payment", cash_per_share_usd="",
                    source_cash_usd="0.0", split_ratio="", source_split_ratio="1.0", scheduled_date="",
                    basis_failure="False", cash_failure="True", event_evidence="", usability="STOP",
                    pay_after_window="UNKNOWN", pay_after_year="UNKNOWN", actual_payment="UNKNOWN", cash_available="UNKNOWN")
    require(all(original.get(name) == value for name, value in expected.items()), key, "ORIGINAL_TERMS_OR_BASIS_MISMATCH")
    for hash_field in ("terms_row_sha256", "close_sha256"):
        value = assumption.get(hash_field)
        require(isinstance(value, str) and fullmatch(r"[a-f0-9]{64}", value) is not None, key, f"BAD_PIN/{hash_field}")
    day = assumption["date"]
    planned = iso(assumption.get("scheduled"), key)
    require(day <= planned and day <= iso(window_end, key) <= END, key, "INCONSISTENT_PLAN_OR_WINDOW")
    amount = assumption.get("historical_share_usd")
    amount_micro(amount, key)
    changes = dict(cash_per_share_usd=amount, source_cash_usd=amount, scheduled_date=planned,
                   source_status="cash_amount_and_payable_supported", cash_failure="False", usability="CONDITIONAL",
                   event_evidence=f"{SCOPE}/{SCENARIO}/{scenario_sha}",
                   pay_after_window="1" if planned > window_end else "0", pay_after_year="1" if planned > END else "0")
    require(changes.keys() == CHANGE_FIELDS and all(original[name] != value for name, value in changes.items()),
            key, "CHANGE_SET_MISMATCH")
    return dict(status="OK", scope=SCOPE, authorization=AUTHORIZATION, key=key,
                original_sha256=event_sha, assumption_sha256=scenario_sha, changes=changes)


def proposal_error(error):
    return {"status": error.status, "issues": [error.issue]}


def propose(request):
    """Возвращает только словарь предложения для трех закрепленных ключей"""
    try:
        key, original, assumption = parsed_request(request)
        require(key in PINS, key, "KEY_OUTSIDE_PINNED_SCENARIO")
        version, end = PINS[key]
        return draft(key, original, assumption, version, end)
    except Refusal as error:
        return proposal_error(error)


def validate_proposal(request, proposal):
    """Проверяет границу предложения, сохраняя исходную строку отдельно"""
    expected = propose(request)
    if expected["status"] != "OK":
        return expected
    key = expected["key"]
    try:
        require(isinstance(proposal, dict), key, "EXPECTED_PROPOSAL")
        require(proposal.keys() == expected.keys(), key, "PROPOSAL_SCHEMA_MISMATCH")
        for field in ("status", "key", "scope", "authorization", "original_sha256", "assumption_sha256"):
            require(proposal[field] == expected[field], key, f"PROPOSAL_MISMATCH/{field}")
        changes = proposal["changes"]
        require(isinstance(changes, dict) and changes.keys() == CHANGE_FIELDS, key, "UNAPPROVED_CHANGE_SET")
        require(changes == expected["changes"], key, "CHANGE_VALUE_MISMATCH")
        return dict(status="OK", scope=SCOPE, authorization=AUTHORIZATION, key=key, proposed_field_count=len(changes))
    except Refusal as error:
        return proposal_error(error)


def propose_synthetic(request, assumption_pin, window_end):
    """Проверяет ту же формулу на вымышленных ключах вне рыночной описи"""
    try:
        key, original, assumption = parsed_request(request)
        class_id = original.get("v1_security_id")
        require(original["security_id"].startswith("SYNTH.") and isinstance(class_id, str) and class_id.startswith("SYNTH."),
                key, "EXPECTED_SYNTHETIC_ISSUE")
        return draft(key, original, assumption, assumption_pin, window_end)
    except Refusal as error:
        return proposal_error(error)
