"""Изолированное сопряжение R74 и R58 на вымышленных источниках"""

from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import sys

from adapter import process


SCOPE = "SYNTHETIC_ONLY"
SECURITY = "SYNTHETIC_01"
OTHER = "SYNTHETIC_02"
SIGNAL = "2030-12-26"
ORIGIN = "2030-12-27"
END = "2030-12-30"
PAST_END_PAY = "2031-01-03"
CAPITAL_MICRO = 100_000_000_000
REFERENCE_CENTS = 10_000
PER_SHARE_MICRO = 550_000
RIGHTS_FILE = "r58/results/sol_3/adapter.py"
PAIR_FILE = "r74/results/sol_3/adapter.py"


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def digest(record):
    return sha256(json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


@contextmanager
def load_source(path, name):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module.process
    finally:
        del sys.modules[name]


class Bridge:
    def __init__(self, paired_use, rights):
        self.paired_use = paired_use
        self.rights = rights

    def paired_response(self, **fields):
        key = {k: fields[k] for k in ("signal", "date", "security_id")}
        raw_event = dict(key, source_kind="synthetic_cash_condition", usability="STOP", note="Вымышленный источник")
        raw_close = dict(key, source_kind="synthetic_close", admissible="UNKNOWN", source_cents=REFERENCE_CENTS)
        event_pin, close_pin = digest(raw_event), digest(raw_close)
        require(event_pin != close_pin, "synthetic fingerprints must designate different sides")
        return self.paired_use(dict(fields, op="paired_use", event_sha256=digest(raw_event), close_sha256=digest(raw_close),
                                    pinned_event_sha256=event_pin, pinned_close_sha256=close_pin,
                                    scenario="PLAN_CLOSE_3", execution_day=False))

    def entitlement(self, quantity, unit, day, scheduled, *, event_selected):
        if unit is None:
            term = ""
        else:
            integer, remainder = divmod(unit, 1_000_000)
            term = f"{integer}.{remainder:06d}"
        key = dict(signal=SIGNAL, date=day, security_id=SECURITY)
        events = []
        if event_selected:
            events.append(dict(key, event_type="dividends", source_status="cash_amount_and_payable_supported",
                               cash_failure="False", basis_failure="False", usability="CONDITIONAL",
                               cash_per_share_usd=term, scheduled_date=scheduled))
        stock, marks = ({SECURITY: quantity}, {SECURITY: REFERENCE_CENTS}) if quantity else ({}, {})
        account = dict(model="H", date=SIGNAL, cash_micro=CAPITAL_MICRO - quantity * REFERENCE_CENTS * 10_000,
                       stock=stock, marks_cents=marks, nav_micro=CAPITAL_MICRO, rights=[], unsettled=[])
        coverage = [dict(key, source_observation="REPORTED" if events else "NO_SOURCE_ROW", event_rows=str(len(events)))]
        universe = [dict(signal=SIGNAL, security_id=SECURITY, active="1")]
        return self.rights(dict(op="rights", model="H", signal=SIGNAL, date=day, days=[SIGNAL, day], account=account,
                                universe=universe, coverage=coverage, events=events))

    def request(self, quantity, projected, *, unit=PER_SHARE_MICRO, day=ORIGIN, scheduled=PAST_END_PAY):
        key = dict(signal=SIGNAL, date=day, security_id=SECURITY)
        pair = self.paired_response(**key, quantity=quantity, per_share_micro=unit, scheduled=scheduled, cents=projected)
        require(pair["status"] == "OK", (key, pair))
        rights = self.entitlement(quantity, unit, day, scheduled, event_selected=pair["used"])
        require(rights["status"] == "OK", (key, rights))
        return dict(key, op="pair_result", quantity=quantity, per_share_micro=unit, scheduled=scheduled,
                    projected_cents=projected, pair=pair, after_quantity=quantity, earned=rights["earned"],
                    prices_cents={SECURITY: projected} if pair["used"] else {}, orders=[])

    def result(self, quantity, projected, **kwargs):
        request = self.request(quantity, projected, **kwargs)
        response = process(request)
        require(response["status"] == "OK", (request, response))
        return response


def bridge_checks(bridge):
    good = bridge.request(21, 9_522)
    empty = bridge.request(0, REFERENCE_CENTS)
    unit_zero = bridge.request(21, 9_522, unit=0)
    same_day = bridge.request(21, 9_522, scheduled=ORIGIN)
    other_right = dict(good["earned"][0], security_id=OTHER)
    foreign_amount = dict(good, earned=[other_right])
    other_valid = dict(good, earned=[other_right, *good["earned"]], prices_cents={**good["prices_cents"], OTHER: 8_100})
    missing_earned = {k: v for k, v in good.items() if k != "earned"}
    missing_source = {k: v for k, v in good.items() if k != "per_share_micro"}
    missing_pair_field = dict(good, pair={k: v for k, v in good["pair"].items() if k != "mark_cents"})

    # При ошибочном вызове R58 с условной строкой для нулевого остатка появляется нулевая запись
    zero_event = bridge.entitlement(0, PER_SHARE_MICRO, ORIGIN, PAST_END_PAY, event_selected=True)
    require(zero_event["status"] == "OK" and len(zero_event["earned"]) == 1, "zero holding negative fixture")
    scenarios = (
        ("ORIGIN_IN_YEAR_PAYMENT_OUTSIDE", good, "OK"),
        ("ZERO_HOLDING_WITHOUT_ACCRUAL", empty, "OK"),
        ("ZERO_AMOUNT_WITH_POSITIVE_HOLDING", unit_zero, "OK"),
        ("SAME_DAY_SCHEDULE", same_day, "OK"),
        ("OTHER_ACCRUAL_ALONGSIDE_TARGET", other_valid, "OK"),
        ("MISSING_SOURCE_FIELD", missing_source, "UNKNOWN"),
        ("MISSING_DECLARED_EARNED_LIST", missing_earned, "STOP"),
        ("MISSING_PAIRED_MARK_FIELD", missing_pair_field, "STOP"),
        ("MISSING_DECLARED_PRICE", dict(good, prices_cents={}), "STOP"),
        ("CHANGED_QUANTITY", dict(good, after_quantity=20), "STOP"),
        ("FOREIGN_ACCRUAL_REPLACES_TARGET", foreign_amount, "STOP"),
        ("DUPLICATE_TARGET", dict(good, earned=good["earned"] * 2), "STOP"),
        ("WRONG_ZERO_HOLDING_ACCRUAL", dict(empty, earned=zero_event["earned"]), "STOP"),
        ("UPSTREAM_UNKNOWN", dict(good, pair=dict(status="UNKNOWN", reason="SOURCE_OMITTED")), "STOP"),
    )
    output = []
    for label, request, status in scenarios:
        original = deepcopy(request)
        result = process(request)
        require(request == original and result["status"] == status, (label, result))
        output.append(dict(scope=SCOPE, case=label, date=request["date"], security_id=request["security_id"],
                           quantity=request["quantity"], after_quantity=request["after_quantity"], scheduled=request["scheduled"],
                           earned_rows=len(request["earned"]) if "earned" in request else None,
                           pair_status=request["pair"]["status"], status=result["status"], reason=result.get("reason"),
                           used=result.get("used"), claim_micro=result.get("claim_micro"),
                           valuation_micro=result.get("valuation_micro"), planned=result.get("planned")))
    return output, dict(scope=SCOPE, request=good, response=process(good))
