"""Точные ценовые границы и изолированные примеры признания права на конец года"""

from fractions import Fraction as F

from synthetic import CAPITAL_MICRO, END, ORIGIN, PAST_END_PAY, REFERENCE_CENTS, SCOPE, require


QX, QY = 21, 20
CENT = 10_000
LOSS_LIMIT = 25_000_000_000
TERMINAL_LIMIT = CAPITAL_MICRO - LOSS_LIMIT
WEIGHTS = (F(1, 9), F(4, 9), F(4, 9))


def sign(value):
    return (value > 0) - (value < 0)


def cent_neighbors(value):
    """Строгие соседи на положительной целочисленной сетке и точное касание"""
    low = (value.numerator - 1) // value.denominator
    high = value.numerator // value.denominator + 1
    tie = int(value) if value.denominator == 1 and value > 0 else None
    return low if low >= 1 else None, tie, max(1, high)


def price_study(bridge):
    benchmark = bridge.result(QY, REFERENCE_CENTS)
    original = bridge.result(QX, REFERENCE_CENTS)
    rights_gap = original["claim_micro"] - benchmark["claim_micro"]
    price_only = F(QY * REFERENCE_CENTS, QX)
    price_with_rights = price_only - F(rights_gap, QX * CENT)
    thresholds, marks_to_check = [], set()
    for metric, equal in (("POSITION_VALUE", price_only), ("VALUE_WITH_RIGHT", price_with_rights)):
        below, tie, above = cent_neighbors(equal)
        marks_to_check.update(p for p in (below, tie, above) if p is not None)
        thresholds.append(dict(scope=SCOPE, metric=metric, q_x=QX, q_y=QY, reference_cents=REFERENCE_CENTS,
                               equality_cents=str(equal), equality_change_bp=str(10_000 * (equal / REFERENCE_CENTS - 1)),
                               nearest_below_cents=below, attainable_tie_cents=tie, nearest_above_cents=above))

    comparisons = []
    for p in sorted(marks_to_check):
        x = bridge.result(QX, p)
        y = benchmark
        require(x["claim_micro"] == original["claim_micro"], "mark altered the claim")
        delta = x["valuation_micro"] - y["valuation_micro"]
        full = delta + rights_gap
        comparisons.append(dict(scope=SCOPE, q_x=QX, q_y=QY, reference_cents=REFERENCE_CENTS,
                                p_x_cents=p, p_y_cents=REFERENCE_CENTS, price_x_change_bp=str(10_000 * (F(p, REFERENCE_CENTS) - 1)),
                                claim_x_micro=x["claim_micro"], claim_y_micro=y["claim_micro"], claim_gap_micro=rights_gap,
                                claim_gap_over_initial=str(F(rights_gap, CAPITAL_MICRO)),
                                claim_gap_over_y_claim=str(F(rights_gap, y["claim_micro"])),
                                value_x_micro=x["valuation_micro"], value_y_micro=y["valuation_micro"], value_gap_micro=delta,
                                value_with_right_gap_micro=full, sign_price=sign(delta), sign_with_right=sign(full),
                                strict_sign_reversal=delta * full < 0))
    return thresholds, comparisons


def terminal_components(base, market_value, claim, origin, payment):
    require(origin <= payment and 0 <= market_value <= base and claim >= 0, "inconsistent terminal example")
    received = claim if payment <= END else 0
    pending = claim if origin <= END < payment else 0
    require(received + pending == (claim if origin <= END else 0), "recognition counted twice")
    return dict(other_nonnegative_assets_micro=base - market_value, marked_position_micro=market_value,
                base_without_event_micro=base, right_micro=claim, open_right_micro=pending, received_cash_micro=received,
                nav_by_origin_micro=base + received + pending, nav_by_payment_micro=base + received)


def risk_row(case, recognition, x1, y1):
    capital_x = [101_000_000_000, x1, 111_000_000_000]
    capital_y = [102_000_000_000, y1, 110_000_000_000]
    require(all(v >= 0 for v in [*capital_x, *capital_y]) and min(WEIGHTS) > F(1, 20), "synthetic risk setup")
    x_losses = [CAPITAL_MICRO - n for n in capital_x]
    y_losses = [CAPITAL_MICRO - n for n in capital_y]
    paired = [x - y for x, y in zip(x_losses, y_losses, strict=True)]
    worst_x, worst_y = max(x_losses), max(y_losses)
    return dict(scope=SCOPE, case=case, recognition=recognition, weights="1/9 4/9 4/9",
                x_regime_0_nav_micro=capital_x[0], x_regime_1_nav_micro=x1, x_regime_2_nav_micro=capital_x[2],
                y_regime_0_nav_micro=capital_y[0], y_regime_1_nav_micro=y1, y_regime_2_nav_micro=capital_y[2],
                x_var95_micro=worst_x, y_var95_micro=worst_y, delta_var95_x_minus_y_micro=worst_x - worst_y,
                paired_lag_var95_micro=max(paired),
                probability_x_lags_y=str(sum(w for w, v in zip(WEIGHTS, paired, strict=True) if v > 0)),
                x_strict_limit_breach=worst_x > LOSS_LIMIT, y_strict_limit_breach=worst_y > LOSS_LIMIT)


def year_study(bridge):
    components, pairs, risks = [], [], []
    cases = (
        ("BELOW_LIMIT_NAV", -1, ORIGIN, PAST_END_PAY),
        ("EXACT_LIMIT_NAV", 0, END, PAST_END_PAY),
        ("ABOVE_LIMIT_NAV", 1, ORIGIN, PAST_END_PAY),
        ("PAID_ON_FINAL_CLOSE", 1, ORIGIN, END),
        ("ORIGIN_AFTER_END", 1, "2031-01-02", PAST_END_PAY),
    )
    for case, delta, origin, paid in cases:
        x = bridge.result(QX, REFERENCE_CENTS, day=origin, scheduled=paid)
        y = bridge.result(QY, REFERENCE_CENTS, day=origin, scheduled=paid)
        base_x = TERMINAL_LIMIT - x["claim_micro"] + delta
        base_y = base_x + 250_000
        books = []
        for book, base, result in (("X", base_x, x), ("Y", base_y, y)):
            state = terminal_components(base, result["valuation_micro"], result["claim_micro"], origin, paid)
            components.append(dict(scope=SCOPE, case=case, book=book, end=END, origin=origin, synthetic_payment_date=paid,
                                   terminal_limit_micro=TERMINAL_LIMIT, **state))
            books.append(state)
        x, y = books
        by_origin = x["nav_by_origin_micro"] - y["nav_by_origin_micro"]
        by_payment = x["nav_by_payment_micro"] - y["nav_by_payment_micro"]
        pairs.append(dict(scope=SCOPE, case=case, end=END, origin=origin, synthetic_payment_date=paid,
                          x_nav_by_origin_micro=x["nav_by_origin_micro"], x_nav_by_payment_micro=x["nav_by_payment_micro"],
                          y_nav_by_origin_micro=y["nav_by_origin_micro"], y_nav_by_payment_micro=y["nav_by_payment_micro"],
                          gap_by_origin_micro=by_origin, gap_by_payment_micro=by_payment,
                          comparison_sign_reversed=by_origin * by_payment < 0,
                          x_strict_breach_by_origin=x["nav_by_origin_micro"] < TERMINAL_LIMIT,
                          x_strict_breach_by_payment=x["nav_by_payment_micro"] < TERMINAL_LIMIT))
        for recognition, key in (("ORIGIN", "nav_by_origin_micro"), ("PAYMENT_ONLY", "nav_by_payment_micro")):
            risks.append(risk_row(case, recognition, x[key], y[key]))
    return components, pairs, risks
