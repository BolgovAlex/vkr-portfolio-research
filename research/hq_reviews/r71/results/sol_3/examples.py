"""Вымышленные суммы и фазы для проверки узкого модуля прав"""

from fractions import Fraction

from adapter import process
from calendar_audit import UNKNOWN


SCOPE = "SYNTHETIC_ONLY"
ORIGIN = "2020-10-01"
DEADLINE = "2020-10-31"
AFTER_HORIZON = "2021-01-08"


def event(sid, quantity, unit, scheduled=DEADLINE):
    return dict(security_id=sid, scheduled=scheduled, quantity_before=quantity, cash_per_share_micro=unit)


def request(regime, *events):
    return dict(op="rights", regime=regime, date=ORIGIN, events=list(events))


def example():
    sample = request(0, event("SYN.CASH", 7, 2_500_000), event("SYN.ZERO", 4, 0),
                     event("SYN.OUTSIDE", 3, 2_500_000, AFTER_HORIZON), event("SYN.ABSENT", 0, None))
    return dict(scope=SCOPE, request=sample, response=process(sample))


def role_cases():
    rows = []
    for label, regime, quantity, unit, sold, market_scale in (
            ("SAME_QUANTITY", 0, 7, 2_500_000, 0, "1/2"),
            ("SAME_QUANTITY", 1, 7, 2_500_000, 0, "1"),
            ("SAME_QUANTITY", 2, 7, 2_500_000, 0, "3/2"),
            ("QUANTITY_CHANGED_BEFORE_ORIGIN", 2, 11, 2_500_000, 0, "3/2"),
            ("SOLD_AT_ORIGIN_CLOSE", 0, 7, 2_500_000, 7, "1/2"),
            ("EXPLICIT_ZERO_AMOUNT", 0, 7, 0, 0, "1/2"),
            ("UNKNOWN_AMOUNT_WITH_POSITION", 0, 7, None, 0, "1/2"),
            ("UNKNOWN_AMOUNT_WITHOUT_POSITION", 0, 0, None, 0, "1/2")):
        response = process(request(regime, event("SYN.CASH", quantity, unit)))
        claims = response.get("claims", [])
        amount = claims[0]["amount_micro"] if claims else None
        rows.append(dict(scope=SCOPE, case=label, regime=regime, illustrative_market_scale=market_scale,
                         quantity_before=quantity, quantity_after_close=quantity - sold, cash_per_share_micro=unit,
                         status=response["status"], reason=response.get("reason"), claim_created=bool(claims),
                         amount_micro=amount,
                         erroneous_scaled_amount_micro=str(Fraction(market_scale) * amount) if amount is not None else None))
    return rows


def cash_examples(calendar, claims):
    items = {right["security_id"]: right for right in claims}
    main, tail = (items[k] for k in ("SYN.CASH", "SYN.OUTSIDE"))
    term = calendar.payment(main["origin"], main["planned"])
    credit = term["model_payment_close"]
    available = term["model_first_open_after_payment"]
    amount, beyond = main["amount_micro"], tail["amount_micro"]
    phases = []
    for sid, planned, step, when, right, cash, spend in (
            ("SYN.CASH", main["planned"], "RIGHT_BEFORE_SALE", ORIGIN, amount, 0, 0),
            ("SYN.CASH", main["planned"], "AFTER_SALE_ON_ORIGIN_CLOSE", ORIGIN, amount, 0, 0),
            ("SYN.CASH", main["planned"], "BEFORE_PAYMENT_CLOSE", credit, amount, 0, 0),
            ("SYN.CASH", main["planned"], "ON_PAYMENT_CLOSE", credit, 0, amount, 0),
            ("SYN.CASH", main["planned"], "FIRST_SUBSEQUENT_OPEN", available, 0, amount, amount),
            ("SYN.OUTSIDE", tail["planned"], "RIGHT_RETAINED_AT_HORIZON", calendar.days[-1], beyond, 0, 0)):
        phases.append(dict(scope=SCOPE, security_id=sid, scheduled=planned, phase=step, date=when,
                           open_right_micro=right, cash_credit_micro=cash, cash_for_trades_at_phase_micro=spend,
                           actual_spendability=UNKNOWN))
    errors = []
    for defect, phase, r, c, faulty_r, faulty_c in (
            ("EARLY_CREDIT_CLEARS_RIGHT", "BEFORE_PAYMENT_CLOSE", amount, 0, 0, amount),
            ("EARLY_CREDIT_KEEPS_RIGHT", "BEFORE_PAYMENT_CLOSE", amount, 0, amount, amount),
            ("DUPLICATE_UNPAID", "BEFORE_PAYMENT_CLOSE", amount, 0, 2 * amount, 0),
            ("DUPLICATE_BOTH_PAID", "AFTER_PAYMENT_CLOSE", 0, amount, 0, 2 * amount),
            ("DUPLICATE_REMAINS_OPEN", "AFTER_PAYMENT_CLOSE", 0, amount, amount, amount),
            ("DROP_RIGHT_DUE_AFTER_HORIZON", "AT_HORIZON", beyond, 0, 0, 0)):
        change_r, change_c = faulty_r - r, faulty_c - c
        errors.append(dict(scope=SCOPE, defect=defect, phase=phase, right_correct_micro=r, cash_correct_micro=c,
                           right_faulty_micro=faulty_r, cash_faulty_micro=faulty_c, rights_error_micro=change_r,
                           cash_error_micro=change_c, nav_error_micro=change_r + change_c))
    return phases, errors
