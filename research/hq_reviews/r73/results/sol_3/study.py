"""Точные границы резерва для двух тарифов при отдельной вымышленной выплате"""

from fractions import Fraction

from adapter import STATES, process


SCOPE = "SYNTHETIC_ONLY"
BUY = "SYNTHETIC.BUY"
BP = (3, 10)
CAPITAL_MICRO = 100_000_000_000
MARK_CENTS = 10_000
DESIRED = 10
BASE_CASH_MICRO = 1_050_500_000
PAYMENT_MICRO = 550_000
BOTH_RATES_CASH_MICRO = 525_000_000


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def capital_share(micro):
    return str(Fraction(micro, CAPITAL_MICRO))


def funds_request(free, right, state):
    return dict(op="funds", free_micro=free, right_micro=right, state=state)


def reserve_unit(limit_cents, bp):
    return limit_cents * (10_000 + bp)


def lots(cash, unit, desired=DESIRED):
    return min(desired, cash // unit)


def threshold(unit, k, free, right):
    """Левая граница включена, правая исключена при данных k и сумме платежа"""
    amount = k * unit
    return max(0, amount - right), amount, amount - free if free < amount else None


def funding_rows(units):
    rows = []
    for case, free in (("COMMON", BASE_CASH_MICRO), ("BOTH_RESPOND", BOTH_RATES_CASH_MICRO)):
        for bp in BP:
            unit = units[bp]
            for state in STATES:
                split = process(funds_request(free, PAYMENT_MICRO, state))
                cash, recv, locked = (split[k] for k in ("cash_micro", "receivable_micro", "locked_micro"))
                require(cash + recv + locked == free + PAYMENT_MICRO, (case, bp, state))
                allowed = lots(cash, unit)
                rows.append(dict(scope=SCOPE, case=case, security_id=BUY, bp=bp, state=state,
                                 free_before_payment_micro=free, right_micro=PAYMENT_MICRO, cash_micro=cash,
                                 receivable_micro=recv, locked_micro=locked, components_micro=cash + recv + locked,
                                 capital_micro=CAPITAL_MICRO, payment_over_capital=capital_share(PAYMENT_MICRO),
                                 cash_over_capital=capital_share(cash), desired=DESIRED, affordable_lots=allowed,
                                 unit_reserve_micro=unit, full_reserve_micro=DESIRED * unit,
                                 full_reserve_over_capital=capital_share(DESIRED * unit),
                                 reserve_for_affordable_lots_micro=allowed * unit,
                                 full_reserve_margin_micro=cash - DESIRED * unit))
    return rows


def intervals(units):
    rows = []
    for bp in BP:
        unit = units[bp]
        for k in range(1, DESIRED + 1):
            low, high, payment_low = threshold(unit, k, BASE_CASH_MICRO, PAYMENT_MICRO)
            rows.append(dict(scope=SCOPE, bp=bp, lot_boundary=k, unit_reserve_micro=unit, reserve_k_micro=high,
                             fixed_payment_micro=PAYMENT_MICRO, cash_min_inclusive_micro=low,
                             cash_max_exclusive_micro=high, fixed_cash_micro=BASE_CASH_MICRO,
                             minimum_payment_inclusive_micro=payment_low,
                             fixed_cash_status="ALREADY_AT_OR_ABOVE" if payment_low is None else "PAYMENT_REQUIRED"))
    shared = []
    for k in range(1, DESIRED + 1):
        low_3, high_3, _ = threshold(units[3], k, BASE_CASH_MICRO, PAYMENT_MICRO)
        low_10, high_10, _ = threshold(units[10], k, BASE_CASH_MICRO, PAYMENT_MICRO)
        low, high = max(low_3, low_10), min(high_3, high_10)
        shared.append(dict(scope=SCOPE, lot_boundary=k, fixed_payment_micro=PAYMENT_MICRO, nonempty=low < high,
                           both_cash_min_inclusive_micro=low if low < high else None,
                           both_cash_max_exclusive_micro=high if low < high else None))
    return rows, shared


def boundary_rows(units):
    rows = []
    for bp in BP:
        unit = units[bp]
        full = DESIRED * unit
        for delta in (-1, 0, 1):
            scenarios = (("CASH_AROUND_FULL_RESERVE", full + delta, 0),
                         ("PAYMENT_AROUND_COMMON_AMOUNT", BASE_CASH_MICRO, PAYMENT_MICRO + delta))
            for case, free, right in scenarios:
                values = process(funds_request(free, right, "AVAILABLE"))
                cash = values["cash_micro"]
                rows.append(dict(scope=SCOPE, case=case, bp=bp, delta_micro=delta, free_micro=free,
                                 right_micro=right, cash_micro=cash, full_reserve_micro=full,
                                 margin_micro=cash - full, affordable_lots=lots(cash, unit)))
    return rows


def ledger_rows(units):
    """Одна перекладка суммы и две ошибки, без расчета каких-либо сделок"""
    free, amount, unit = BASE_CASH_MICRO, PAYMENT_MICRO, units[10]
    total = free + amount
    other_assets = CAPITAL_MICRO - total
    inputs = [(state, funds_request(free, amount, state)) for state in STATES]
    inputs += [("DOUBLE_COUNTED_PAYMENT", funds_request(total, amount, "AVAILABLE")),
               ("PREMATURE_CASH", funds_request(free, amount, "AVAILABLE")),
               ("MISSING_AVAILABILITY", funds_request(free, amount, None))]
    rows = []
    for case, request in inputs:
        response = process(request)
        cash, recv, locked = (response.get(k) for k in ("cash_micro", "receivable_micro", "locked_micro"))
        nav = cash + recv + locked if cash is not None else None
        effect = nav - total if nav is not None else None
        status, reason = response["status"], response.get("reason")
        if case == "DOUBLE_COUNTED_PAYMENT":
            require(effect == amount, case)
            status, reason = "STOP", "PAYMENT_ALREADY_INCLUDED_IN_FREE_CASH"
        if case == "PREMATURE_CASH":
            require(effect == 0 and cash == total, case)
            status, reason = "STOP", "PAID_LOCKED_MISCLASSIFIED_AS_AVAILABLE"
        known_lots = lots(cash, unit) if cash is not None else None
        expected_cash = None
        if cash is not None:
            expected_cash = total if case in ("AVAILABLE", "DOUBLE_COUNTED_PAYMENT") else free
        rows.append(dict(scope=SCOPE, bp=10, case=case, input_free_micro=request["free_micro"], right_micro=amount,
                         presented_state=request["state"], funds_status=response["status"], illustration_status=status,
                         reason=reason, cash_micro=cash, receivable_micro=recv, locked_micro=locked,
                         reference_components_micro=total, components_micro=nav, component_error_micro=effect,
                         reference_cash_micro=expected_cash, cash_error_micro=cash - expected_cash if cash is not None else None,
                         other_fixed_assets_micro=other_assets, reference_nav_micro=CAPITAL_MICRO,
                         shown_nav_micro=other_assets + nav if nav is not None else None,
                         affordable_lots=known_lots, min_affordable_lots_if_state_missing=lots(free, unit) if cash is None else None,
                         max_affordable_lots_if_state_missing=lots(total, unit) if cash is None else None))
    return rows
