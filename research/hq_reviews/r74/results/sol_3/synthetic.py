"""Вымышленная проверка внешних отпечатков и денежных контрпримеров"""

from bisect import bisect_left
from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json

from adapter import process
from projection import KEY, REGIMES, require


SCOPE = "SYNTHETIC_ONLY"
CAPITAL_MICRO = 100_000_000_000
BEFORE_CASH_MICRO = 99_990_000
REQUIRED_CASH_MICRO = 100_000_000
NOMINAL_CENTS = 10_000
DAYS = ("2030-01-03", "2030-01-04", "2030-01-07", "2030-01-08", "2030-01-09", "2030-01-10",
        "2030-01-11", "2030-01-14")
WINDOW_BY_DAY = {day: "2030-01-02" if day <= "2030-01-07" else "2030-01-07" for day in DAYS}
MAIN_KEY = ("2030-01-02", "2030-01-04", "SYNTHETIC.INCOME")
TAIL_KEY = ("2030-01-07", "2030-01-10", "SYNTHETIC.TAIL")
ZERO_KEY = ("2030-01-07", "2030-01-11", "SYNTHETIC.ZERO")


@dataclass(frozen=True, slots=True)
class Pins:
    event_sha256: str
    close_sha256: str
    scheduled: str
    per_share_micro: int
    marks: tuple[int, int, int]
    execution_day: bool = False


def canonical_sha256(record):
    content = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return sha256(content).hexdigest()


def fixture():
    registry, rows = {}, {}
    for key, planned, unit in ((MAIN_KEY, "2030-01-09", 550_000), (TAIL_KEY, "2030-01-17", 550_000),
                               (ZERO_KEY, "2030-01-11", 0)):
        common = dict(zip(KEY, key), scope=SCOPE)
        event = dict(common, event_type="dividends", source_status="STOP", scheduled_date="", cash_failure=True,
                     source_label="Вымышленное свидетельство")
        closing = dict(common, phase="close", source_cents=NOMINAL_CENTS, admissible="UNKNOWN",
                       currency="USD", source_label="Вымышленная отметка")
        registry[key] = Pins(canonical_sha256(event), canonical_sha256(closing), planned, unit, (5_000, 10_000, 15_000))
        rows[key] = event, closing
    return registry, rows


def bind(registry, key, regime, quantity, event, closing):
    """Внешняя сверка с условием для ключа до передачи уже связанной пары"""
    pin = registry.get(key)
    if pin is None:
        return None, dict(status="STOP", reason="PAIR_KEY_NOT_PINNED")
    if regime not in REGIMES:
        return None, dict(status="STOP", reason="INVALID_REGIME")
    hashes = {}
    for side, row in (("event", event), ("close", closing)):
        if row is None:
            hashes[side] = None
            continue
        if not isinstance(row, dict) or row.get("scope") != SCOPE or tuple(row.get(k) for k in KEY) != key:
            return None, dict(status="STOP", reason="SOURCE_KEY_MISMATCH", side=side)
        try:
            hashes[side] = canonical_sha256(row)
        except (TypeError, ValueError):
            return None, dict(status="STOP", reason="INVALID_SOURCE_RECORD", side=side)
    request = dict(zip(KEY, key), op="paired_use", scheduled=pin.scheduled, quantity=quantity,
                   per_share_micro=pin.per_share_micro, cents=pin.marks[int(regime)], event_sha256=hashes["event"],
                   close_sha256=hashes["close"], pinned_event_sha256=pin.event_sha256, pinned_close_sha256=pin.close_sha256,
                   scenario="PLAN_CLOSE_3", execution_day=pin.execution_day)
    return request, process(request)


def planned_timing(origin, planned):
    if planned is None:
        return None, None
    p = bisect_left(DAYS, planned)
    if p == len(DAYS):
        return None, "AFTER_HORIZON"
    day = DAYS[p]
    return day, "ORIGIN_WINDOW" if WINDOW_BY_DAY[day] == WINDOW_BY_DAY[origin] else "NEXT_WINDOW"


def examples():
    registry, rows = fixture()
    event, closing = rows[MAIN_KEY]
    tail_event, tail_close = rows[TAIL_KEY]
    changed_day = dict(event, date="2030-01-07")
    changed_event = dict(event, source_label="Иное свидетельство")
    changed_close = dict(closing, source_label="Иная версия отметки")
    examples = []
    for label, key, regime, quantity, e, c in (
            ("POSITIVE_RIGHT", MAIN_KEY, "0", 20, event, closing),
            ("POSITIVE_RIGHT", MAIN_KEY, "1", 20, event, closing),
            ("POSITIVE_RIGHT", MAIN_KEY, "2", 20, event, closing),
            ("ZERO_POSITION", MAIN_KEY, "1", 0, event, closing),
            ("ZERO_AMOUNT", ZERO_KEY, "1", 20, *rows[ZERO_KEY]),
            ("PAYMENT_AFTER_HORIZON", TAIL_KEY, "1", 20, tail_event, tail_close),
            ("FOREIGN_PAIR", MAIN_KEY, "1", 20, tail_event, tail_close),
            ("FOREIGN_CLOSE_SAME_PRICE", MAIN_KEY, "1", 20, event, tail_close),
            ("SHIFTED_EVENT_DAY", MAIN_KEY, "1", 20, changed_day, closing),
            ("CHANGED_EVENT_FINGERPRINT", MAIN_KEY, "1", 20, changed_event, closing),
            ("CHANGED_CLOSE_FINGERPRINT_SAME_PRICE", MAIN_KEY, "1", 20, event, changed_close),
            ("CHANGED_CLOSE_WITH_ZERO_POSITION", MAIN_KEY, "1", 0, event, changed_close),
            ("MISSING_CLOSE", MAIN_KEY, "1", 20, event, None)):
        request, response = bind(registry, key, regime, quantity, e, c)
        receipt, timing = planned_timing(key[1], response.get("planned"))
        examples.append(dict(scope=SCOPE, case=label, signal=key[0], date=key[1], security_id=key[2], regime=regime,
                             quantity=quantity, status=response["status"], reason=response.get("reason"), side=response.get("side"),
                             used=response.get("used"), claim_micro=response.get("claim_micro"),
                             mark_cents=response.get("mark_cents"), planned=response.get("planned"),
                             model_payment_close=receipt, timing=timing, actual_spendability="UNKNOWN",
                             event_sha256=request["event_sha256"] if request else None,
                             close_sha256=request["close_sha256"] if request else None,
                             pinned_event_sha256=registry[key].event_sha256, pinned_close_sha256=registry[key].close_sha256))

    request, response = bind(registry, MAIN_KEY, "1", 20, event, closing)
    require(response["status"] == "OK" and response["used"], "synthetic example")
    sample = dict(scope=SCOPE, request=request, response=response)
    unique_origins, repeated = set(), []
    for number in (1, 2):
        result = process(request)
        require(result == response, "repeated read changed response")
        reference = request["security_id"], request["date"]
        distinct_before = len(unique_origins)
        unique_origins.add(reference)
        repeated.append(dict(scope=SCOPE, read=number, security_id=request["security_id"], origin=request["date"],
                             mark_cents=result["mark_cents"], claim_micro=result["claim_micro"],
                             new_distinct_origin=len(unique_origins) > distinct_before, distinct_origins=len(unique_origins)))
    return examples, sample, repeated


def nav_errors(examples):
    output = []
    for case in examples:
        if case["case"] != "POSITIVE_RIGHT":
            continue
        q, amount, mark = (case[k] for k in ("quantity", "claim_micro", "mark_cents"))
        other = CAPITAL_MICRO - BEFORE_CASH_MICRO - q * NOMINAL_CENTS * 10_000 - amount
        marked = q * mark * 10_000
        scale = Fraction(mark, NOMINAL_CENTS)
        scaled_claim = amount * scale
        require(scaled_claim.denominator == 1, "fractional microdollar in synthetic counterexample")
        cash_after = BEFORE_CASH_MICRO + amount
        nav_before = other + marked + BEFORE_CASH_MICRO + amount
        for error, faulty_claim, faulty_cash in (
                ("PRICE_WITHOUT_RIGHT", 0, BEFORE_CASH_MICRO),
                ("SCALED_DIVIDEND", int(scaled_claim), BEFORE_CASH_MICRO),
                ("PREMATURE_TRANSFER", 0, cash_after),
                ("PREMATURE_CREDIT_AND_RETAINED_RIGHT", amount, cash_after)):
            delta_r, delta_c = faulty_claim - amount, faulty_cash - BEFORE_CASH_MICRO
            delta = delta_r + delta_c
            output.append(dict(scope=SCOPE, regime=case["regime"], error=error, quantity=q, nominal_cents=NOMINAL_CENTS,
                               mark_cents=mark, illustrative_scale=str(scale), initial_capital_micro=CAPITAL_MICRO,
                               claim_correct_micro=amount, available_correct_micro=BEFORE_CASH_MICRO,
                               claim_faulty_micro=faulty_claim, available_faulty_micro=faulty_cash,
                               nav_correct_micro=nav_before, nav_faulty_micro=nav_before + delta,
                               claim_error_micro=delta_r, cash_error_micro=delta_c, nav_error_micro=delta,
                               nav_error_over_initial=str(Fraction(delta, CAPITAL_MICRO)),
                               cash_error_over_initial=str(Fraction(delta_c, CAPITAL_MICRO)),
                               purchase_threshold_micro=REQUIRED_CASH_MICRO,
                               reference_covers_threshold=BEFORE_CASH_MICRO >= REQUIRED_CASH_MICRO,
                               faulty_covers_threshold=faulty_cash >= REQUIRED_CASH_MICRO))
    return output
