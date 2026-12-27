"""Точные границы цены и обеспечения для вымышленных примеров R73"""

from fractions import Fraction


FEES_BP = (3, 10)
MARKS_CENTS = (200, 2000, 20000, 203, 1997)
CENT_MICRO = 10_000
USD_MICRO = 1_000_000
BP_PER_ONE = 10_000
PERCENT_PER_ONE = 100

SETUP_MARK_CENTS = 10_000
SETUP_SHARES = 10
OPENING_CASH_MICRO = 1_050_500_000
RIGHT_MICRO = 550_000
INITIAL_CAPITAL_MICRO = 100_000 * USD_MICRO
SCOPE = "SYNTHETIC_ONLY"


def _limits(mark_cents):
    return mark_cents * 105 // 100, (mark_cents * 95 + 99) // 100


def _price_row(mark_cents, side, limit_cents, bp):
    direction = 1 if side == "BUY" else -1
    adverse_ticks = abs(limit_cents - mark_cents)
    actual_move = Fraction(adverse_ticks, mark_cents)
    fee_rate = Fraction(bp, BP_PER_ONE)
    cross = direction * actual_move * fee_rate
    all_in_loss = actual_move + fee_rate + cross
    mark_usd = Fraction(mark_cents, 100)
    nominal_usd = Fraction(limit_cents, 100)
    fee_usd = nominal_usd * fee_rate
    effective_usd = nominal_usd + direction * fee_usd

    return {
        "scope": SCOPE,
        "mark_cents": mark_cents,
        "mark_usd": mark_usd,
        "side": side,
        "bp": bp,
        "price_tick_cents": 1,
        "limit_cents": limit_cents,
        "limit_usd": nominal_usd,
        "first_outside_limit_cents": limit_cents + direction,
        "adverse_move_ticks": adverse_ticks,
        "adverse_move_usd_per_share": abs(nominal_usd - mark_usd),
        "adverse_move_pct_of_mark": actual_move * PERCENT_PER_ONE,
        "adverse_move_bp_of_mark": actual_move * BP_PER_ONE,
        "fee_at_limit_usd_per_share": fee_usd,
        "effective_price_usd_per_share": effective_usd,
        "all_in_adverse_usd_per_share": all_in_loss * mark_usd,
        "all_in_adverse_pct_of_mark": all_in_loss * PERCENT_PER_ONE,
        "all_in_adverse_bp_of_mark": all_in_loss * BP_PER_ONE,
        "additive_adverse_bp_of_mark": actual_move * BP_PER_ONE + bp,
        "cross_term_bp_of_mark": cross * BP_PER_ONE,
        "additive_minus_exact_bp_of_mark": -cross * BP_PER_ONE,
    }


def _price_rows():
    rows = []
    for mark_cents in MARKS_CENTS:
        buy_limit, sell_limit = _limits(mark_cents)
        for side, limit in (("BUY", buy_limit), ("SELL", sell_limit)):
            for bp in FEES_BP:
                rows.append(_price_row(mark_cents, side, limit, bp))
    return rows


def _cash_cases(own_reserve, joint_reserve):
    yield "OPEN_RIGHT", OPENING_CASH_MICRO, RIGHT_MICRO, "OPEN"
    yield "PAID_LOCKED_RIGHT", OPENING_CASH_MICRO, RIGHT_MICRO, "PAID_LOCKED"
    yield "AVAILABLE_RIGHT", OPENING_CASH_MICRO, RIGHT_MICRO, "AVAILABLE"
    for label, amount in (("OWN_RESERVE", own_reserve), ("COMMON_RESERVE", joint_reserve)):
        for edge, offset in (("BELOW", -1), ("EQUAL", 0), ("ABOVE", 1)):
            yield f"{label}_{edge}", amount + offset, 0, "CASH_ONLY"


def _reserve_outcome(price_cents, limit_cents, reserve_margin_micro):
    if reserve_margin_micro < 0:
        return "STOP", "INSUFFICIENT_LIMIT_RESERVE", "RESERVE", "NOT_REACHED", 0, None
    if price_cents > limit_cents:
        return "OK", "PRICE_ABOVE_LIMIT", "LIMIT", "REFUSED", SETUP_SHARES, 0
    return "OK", "", "NONE", "WITHIN_LIMIT", SETUP_SHARES, SETUP_SHARES


def _reserve_rows(reserve_by_bp_micro, common_reserve_micro, buy_limit_cents):
    rows = []
    for bp in FEES_BP:
        own_reserve = reserve_by_bp_micro[str(bp)]
        unit_reserve = buy_limit_cents * (CENT_MICRO + bp)
        for cash_case, free, right, right_state in _cash_cases(own_reserve, common_reserve_micro):
            cash = free + (right if right_state == "AVAILABLE" else 0)
            margin = cash - own_reserve
            for price_case, price_cents in (
                ("AT_SIGNAL_MARK", SETUP_MARK_CENTS),
                ("AT_LIMIT", buy_limit_cents),
                ("ABOVE_LIMIT_ONE_TICK", buy_limit_cents + 1),
            ):
                status, reason, first, limit_status, sent, filled = _reserve_outcome(
                    price_cents, buy_limit_cents, margin
                )
                gross = price_cents * filled * CENT_MICRO if filled is not None else None
                fee = price_cents * filled * bp if filled is not None else None
                paid = gross + fee if gross is not None and fee is not None else None
                rows.append({
                    "scope": SCOPE,
                    "bp": bp,
                    "cash_case": cash_case,
                    "right_state": right_state,
                    "right_micro": right,
                    "free_before_right_micro": free,
                    "available_cash_micro": cash,
                    "available_cash_usd": Fraction(cash, USD_MICRO),
                    "available_cash_pct_initial": Fraction(cash * PERCENT_PER_ONE, INITIAL_CAPITAL_MICRO),
                    "requested_shares": SETUP_SHARES,
                    "cash_capped_shares": min(SETUP_SHARES, cash // unit_reserve),
                    "limit_cents": buy_limit_cents,
                    "required_reserve_micro": own_reserve,
                    "required_reserve_usd": Fraction(own_reserve, USD_MICRO),
                    "required_reserve_pct_initial": Fraction(own_reserve * PERCENT_PER_ONE, INITIAL_CAPITAL_MICRO),
                    "reserve_margin_micro": margin,
                    "reserve_margin_usd": Fraction(margin, USD_MICRO),
                    "reserve_margin_pct_initial": Fraction(margin * PERCENT_PER_ONE, INITIAL_CAPITAL_MICRO),
                    "price_case": price_case,
                    "execution_price_cents": price_cents,
                    "status": status,
                    "reason": reason,
                    "first_binding_stage": first,
                    "limit_check_status": limit_status,
                    "sent": sent,
                    "filled": filled,
                    "gross_micro": gross,
                    "fee_micro": fee,
                    "paid_usd": Fraction(paid, USD_MICRO) if paid is not None else None,
                    "paid_pct_initial": (
                        Fraction(paid * PERCENT_PER_ONE, INITIAL_CAPITAL_MICRO) if paid is not None else None
                    ),
                })
    return rows


def _fee_in_limit_rows():
    rows = []
    for side, limit_cents in zip(("BUY", "SELL"), _limits(SETUP_MARK_CENTS), strict=True):
        for bp in FEES_BP:
            price_row = _price_row(SETUP_MARK_CENTS, side, limit_cents, bp)
            nominal_usd = price_row["limit_usd"]
            effective_usd = price_row["effective_price_usd_per_share"]
            mixed_accepts = effective_usd <= nominal_usd if side == "BUY" else effective_usd >= nominal_usd
            rows.append({
                "scope": SCOPE,
                "side": side,
                "bp": bp,
                "mark_usd": price_row["mark_usd"],
                "limit_cents": limit_cents,
                "close_cents": limit_cents,
                "nominal_limit_accepts": True,
                "effective_price_usd_per_share": effective_usd,
                "fee_in_limit_would_accept": mixed_accepts,
            })
    return rows


def fee_boundaries():
    """Возвращает точные сценарные границы для таблиц и раздела ВКР"""
    prices = _price_rows()
    buy_limit, _ = _limits(SETUP_MARK_CENTS)
    reserves = {
        str(bp): SETUP_SHARES * buy_limit * (CENT_MICRO + bp)
        for bp in FEES_BP
    }
    common_reserve = max(reserves.values())
    cash_rows = _reserve_rows(reserves, common_reserve, buy_limit)
    mixed = _fee_in_limit_rows()

    return {
        "summary": {
            "scope": SCOPE,
            "price_rows": len(prices),
            "reserve_rows": len(cash_rows),
            "fee_in_limit_examples": len(mixed),
            "requested_shares": SETUP_SHARES,
            "mark_cents": SETUP_MARK_CENTS,
            "buy_limit_cents": buy_limit,
            "initial_capital_micro": INITIAL_CAPITAL_MICRO,
            "opening_cash_micro": OPENING_CASH_MICRO,
            "right_micro": RIGHT_MICRO,
            "reserve_by_bp_micro": reserves,
            "common_reserve_micro": common_reserve,
            "baseline_margin_by_bp_micro": {bp: OPENING_CASH_MICRO - reserve for bp, reserve in reserves.items()},
            "available_margin_by_bp_micro": {
                bp: OPENING_CASH_MICRO + RIGHT_MICRO - reserve for bp, reserve in reserves.items()
            },
            "equal_percent_marks_cents": [200, 2000, 20000],
            "equal_percent_adverse_ticks": [10, 100, 1000],
        },
        "rows": {
            "price_boundaries.csv": prices,
            "reserve_frontier.csv": cash_rows,
            "fee_in_limit_counterexamples.csv": mixed,
        },
    }
