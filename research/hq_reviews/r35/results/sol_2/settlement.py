"""Прием подтвержденного искусственного платежа между сессиями"""

import json
from pathlib import Path
import re

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r34.results.sol_2.inputs import ROOT, digest
from research.hq_reviews.r35.fixtures import encode


DEMO = "research/hq_reviews/r35/inputs/synthetic.json"
SCOPE = "SYNTHETIC"
AUTHORIZATION = "NOT_GRANTED"
REPLY_FIELDS = {"status", "reason", "scope", "authorization"}
RIGHT_KEY = ("model", "security_id", "origin")
PAYMENT_FIELDS = {*RIGHT_KEY, "planned", "date", "amount_usd", "reference"}


def pins():
    return json.loads(Path(__file__).with_name("input_pins.json").read_bytes())


def _checked_bytes(path, expected):
    raw = (ROOT / path).read_bytes()
    if digest(raw) != expected:
        raise ValueError(f"input_hash_mismatch: {path}")
    return raw


def verify_inputs():
    manifest = pins()
    for path, expected in manifest["files"].items():
        _checked_bytes(path, expected)
    return manifest["revision"]


def load_demo():
    return json.loads(_checked_bytes(DEMO, pins()["files"][DEMO]))


def _receipt(status, reason, before=None, after=None):
    if after is None:
        after = before
    return dict(status=status, reason=reason, scope=SCOPE, authorization=AUTHORIZATION,
                before=None if before is None else ledger.snapshot(before),
                after=None if after is None else ledger.snapshot(after))


def _opening(demo, right):
    claim = ledger.Right(right["security_id"], right["origin"], right["planned"], ledger.money(right["amount_usd"]))
    return ledger.State(right["model"], demo["start"], ledger.AFTER, ledger.money(demo["opening_cash_usd"]), (),
                        rights=(claim,))


def _post(demo, before, payments):
    """Провести уже проверенные платежи одной транзакцией учета"""
    events = tuple(ledger.Event(p["model"], p["date"], p["security_id"], ledger.PAYMENT, p["origin"],
                                ledger.money(p["amount_usd"])) for p in payments)
    session = ledger.Session(demo["session"], (), (), {}, True, off_session_payments=events)
    calendar = ledger.Calendar((demo["start"], demo["session"]), {})
    try:
        posted = ledger.advance(before, calendar, session)
    except ledger.LedgerError as error:
        return _receipt(error.issue["status"], error.issue["reason"], before)
    return _receipt("PASS", "", before, posted.state)


def _payment_error(payment, notice):
    if (not isinstance(payment, dict) or set(payment) != PAYMENT_FIELDS
            or not all(isinstance(value, str) for value in payment.values())):
        return "invalid_payment_fields"
    if any(payment[key] != notice[key] for key in RIGHT_KEY):
        return "payment_key_mismatch"
    if (payment["planned"], payment["date"]) != (notice["planned"], notice["paid_date"]):
        return "payment_date_mismatch"
    amount = payment["amount_usd"]
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", amount):
        return "payment_amount_mismatch"
    try:
        equal_amount = ledger.money(amount) == ledger.money(notice["amount_usd"])
    except ValueError:
        equal_amount = False
    if not equal_amount:
        return "payment_amount_mismatch"
    if payment["reference"] != notice["reference"]:
        return "payment_reference_mismatch"
    return ""


def check(case, provider):
    """Принять один элемент описи, вернуть квитанцию со снимками до и после"""
    demo = load_demo()
    right = case.get("right") if isinstance(case, dict) else None
    approved = next((entry for entry in demo["cases"] if entry["right"] == right), None)
    if approved is None:
        return _receipt("STOP", "right_outside_synthetic_manifest")

    before = _opening(demo, approved["right"])
    expected = approved["notice_sha256"]
    if case.get("notice_sha256") != expected:
        return _receipt("STOP", "notice_pin_mismatch", before)
    notice = case.get("notice")
    try:
        raw = None if notice is None else encode(notice)
    except (TypeError, ValueError):
        return _receipt("STOP", "invalid_notice", before)
    if raw is not None and digest(raw) != expected:
        return _receipt("STOP", "notice_hash_mismatch", before)

    try:
        reply = provider(dict(approved["right"]), raw, expected)
    except Exception:
        return _receipt("STOP", "provider_refused", before)
    if (not isinstance(reply, dict) or not REPLY_FIELDS <= reply.keys()
            or (reply["scope"], reply["authorization"]) != (SCOPE, AUTHORIZATION)
            or not isinstance(reply["reason"], str)):
        return _receipt("STOP", "invalid_provider_response", before)
    if reply["status"] in ("UNKNOWN", "STOP") and reply.keys() == REPLY_FIELDS:
        return _receipt(reply["status"], reply["reason"], before)
    if reply["status"] != "PASS" or reply.keys() != REPLY_FIELDS | {"payment"}:
        return _receipt("STOP", "invalid_provider_response", before)
    if raw is None:
        return _receipt("STOP", "payment_without_notice", before)
    payment = reply["payment"]
    issue = _payment_error(payment, approved["notice"])
    if issue:
        return _receipt("STOP", issue, before)
    result = _post(demo, before, (payment,))
    if result["status"] == "PASS":
        result["payment"] = dict(payment)
    return result
