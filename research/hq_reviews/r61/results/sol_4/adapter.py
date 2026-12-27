"""Подготовка условного предложения по цене без применения к входной строке"""

from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re


SCENARIO = "PLAN_CLOSE_3"
PATHS = ("nominal", "zero")
SCOPE = "SCENARIO_ONLY"
AUTHORIZATION = "NOT_GRANTED"
SYNTHETIC_ID = re.compile(r"SYNTHETIC\.[A-Z0-9][A-Z0-9._-]*")
DIGEST = re.compile(r"[0-9a-f]{64}")
FIELDS = frozenset(("cash_failure", "admissible", "admissible_close_usd", "reason"))
SOURCE_EVIDENCE = {
    "source_rows": "1",
    "source_status": "conditional_nominal_vendor_close",
    "cash_failure": "true",
    "basis_failure": "false",
    "unit": "USD",
    "unit_evidence": "nominal_close_candidate_usd",
    "admissible": "UNKNOWN",
    "admissible_close_usd": "",
    "reason": "CASH_FAILURE",
}
MARKET_ASSUMPTIONS = {
    "2020-05-29/2020-06-12/CUSIP.58933Y105": "21b28ed03a47e8d6624bcd13b600a1a882986f0bdccdcc4747b524177aab24df",
    "2020-09-30/2020-10-08/CUSIP.00206R102": "51c758b0f44c480e843e913066e18f5a3ae06244d2fa416e1ebf4034ee00f919",
    "2020-11-30/2020-12-14/CUSIP.58933Y105": "8abc221ad079e94d260c418a6a7f2c0e126255f15287496c5a5e7bb57682a4b8",
}


class ProposalIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason):
    if not condition:
        raise ProposalIssue("STOP", key, reason)


def iso(value, key):
    if not isinstance(value, str):
        raise ProposalIssue("STOP", key, "INVALID_DATE")
    try:
        normalized = date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise ProposalIssue("STOP", key, "INVALID_DATE") from error
    require(normalized == value, key, "INVALID_DATE")
    return normalized


def decimal_value(raw, key):
    if raw in (None, "", "UNKNOWN"):
        raise ProposalIssue("UNKNOWN", key, "SOURCE_VALUE_MISSING")
    if not isinstance(raw, str):
        raise ProposalIssue("STOP", key, "EXPECTED_DECIMAL_STRING")
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ProposalIssue("STOP", key, "INVALID_DECIMAL") from error
    require(value.is_finite(), key, "NONFINITE_VALUE")
    return value


def fingerprint(row):
    payload = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


def object_digest(row, key):
    try:
        return fingerprint(row)
    except (TypeError, ValueError) as error:
        raise ProposalIssue("STOP", key, "NONCANONICAL_JSON") from error


def proposal(request):
    if not isinstance(request, dict):
        raise ProposalIssue("STOP", "request", "EXPECTED_OBJECT")
    require(request.get("scenario") == SCENARIO, "scenario", "INVALID_SCENARIO")
    require(request.get("path") in PATHS, "path", "INVALID_PATH")
    signal, session = iso(request.get("signal"), "signal"), iso(request.get("date"), "date")
    issue = request.get("security_id")
    if not isinstance(issue, str) or not issue.strip() or "/" in issue:
        raise ProposalIssue("STOP", "security_id", "INVALID_SECURITY_ID")
    key = f"{signal}/{session}/{issue}"
    require(signal < session, key, "INVALID_SIGNAL_ORDER")
    original, assumption = request.get("original"), request.get("assumption")
    if original is None or assumption is None:
        raise ProposalIssue("UNKNOWN", key, "MISSING_ORIGINAL_OR_ASSUMPTION")
    if not isinstance(original, dict) or not isinstance(assumption, dict):
        raise ProposalIssue("STOP", key, "EXPECTED_ORIGINAL_AND_ASSUMPTION_OBJECTS")
    for name, value in (("signal", signal), ("date", session), ("security_id", issue)):
        require(original.get(name) == value, key, f"ORIGINAL_KEY_CONFLICT/{name}")
        require(assumption.get(name) == value, key, f"ASSUMPTION_KEY_CONFLICT/{name}")

    require(assumption.get("scenario") == SCENARIO and assumption.get("scope") == SCOPE
            and assumption.get("authorization") == AUTHORIZATION, key, "ASSUMPTION_SCOPE_CONFLICT")
    original_sha = object_digest(original, f"{key}/original")
    assumption_sha = object_digest(assumption, f"{key}/assumption")
    require(assumption.get("close_sha256") == original_sha, key, "ORIGINAL_SHA256_CONFLICT")
    if SYNTHETIC_ID.fullmatch(issue) is None:
        require(MARKET_ASSUMPTIONS.get(key) == assumption_sha, key, "UNPINNED_MARKET_ASSUMPTION")

    for name in ("event_sha256", "terms_row_sha256"):
        value = assumption.get(name)
        require(isinstance(value, str) and DIGEST.fullmatch(value) is not None, key, f"INVALID_DIGEST/{name}")
    require(assumption.get("currency") == "USD" and assumption.get("security_class") == "COMMON",
            key, "ASSUMPTION_CURRENCY_OR_CLASS_CONFLICT")
    require(iso(assumption.get("scheduled"), f"{key}/scheduled") >= session, key, "PAYMENT_BEFORE_EX_DATE")
    amount = decimal_value(assumption.get("historical_share_usd"), f"{key}/historical_share_usd")
    require(amount > 0, key, "NONPOSITIVE_SCENARIO_AMOUNT")

    for name, value in SOURCE_EVIDENCE.items():
        require(original.get(name) == value, key, f"ORIGINAL_FIELD_CONFLICT/{name}")
    factor = decimal_value(original.get("share_factor_from_anchor"), f"{key}/share_factor_from_anchor")
    require(factor == 1, key, "ORIGINAL_SHARE_FACTOR_NOT_ONE")
    raw = original.get("source_close_usd")
    price = decimal_value(raw, f"{key}/source_close_usd")
    require(price > 0, key, "NONPOSITIVE_SOURCE_CLOSE")
    numerator, denominator = price.as_integer_ratio()
    require((numerator * 100) % denominator == 0, key, "SOURCE_CLOSE_NOT_IN_CENTS")
    assumed_price = decimal_value(assumption.get("nominal_close_usd"), f"{key}/nominal_close_usd")
    require(assumed_price == price, key, "ASSUMPTION_PRICE_CONFLICT")

    return {
        "status": "OK", "scope": SCOPE, "authorization": AUTHORIZATION,
        "key": key, "original_sha256": original_sha, "assumption_sha256": assumption_sha,
        "changes": {"cash_failure": "false", "admissible": "OK", "admissible_close_usd": raw, "reason": ""},
    }


def propose(request):
    """Проверяет одну строку и возвращает только разрешенные поля предложения"""
    try:
        return proposal(request)
    except ProposalIssue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}]}


def validate_packet(requests):
    """Проверяет все три ключа отдельно в каждом из двух путей"""
    if not isinstance(requests, list):
        return {"status": "STOP", "issues": [{"key": "packet", "reason": "EXPECTED_REQUEST_LIST"}]}
    expected = [(path, key) for path in PATHS for key in sorted(MARKET_ASSUMPTIONS)]
    indexed = {}
    for request in requests:
        result = propose(request)
        if result["status"] != "OK":
            return result
        path, key = request["path"], result["key"]
        tag = path, key
        if tag not in expected or tag in indexed:
            reason = "DUPLICATE_PROPOSAL" if tag in indexed else "UNEXPECTED_PROPOSAL_KEY"
            return {"status": "STOP", "issues": [{"key": f"{path}/{key}", "reason": reason}]}
        indexed[tag] = result
    missing = [{"key": f"{path}/{key}", "reason": "MISSING_PROPOSAL"}
               for path, key in expected if (path, key) not in indexed]
    if missing:
        return {"status": "UNKNOWN", "issues": missing}
    for key in MARKET_ASSUMPTIONS:
        if indexed["nominal", key] != indexed["zero", key]:
            return {"status": "STOP", "issues": [{"key": key, "reason": "PATH_PROPOSAL_CONFLICT"}]}
    return {
        "status": "OK", "scope": SCOPE, "authorization": AUTHORIZATION,
        "proposals": [{"path": path, "proposal": indexed[path, key]} for path, key in expected],
    }
