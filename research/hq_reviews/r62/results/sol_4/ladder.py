"""Искусственный пятиуровневый стакан с целыми лотами и точным расчетом цены"""

from fractions import Fraction


SIDE_SIGN = {"buy": 1, "sell": -1}
TIER_COUNT = 5
FEE_MICRO_PER_CENT = 3


def _side_sign(side, quantity, close_cents, limit_cents, depth):
    if side not in SIDE_SIGN:
        raise ValueError("INVALID_SIDE")
    for value, label in ((quantity, "QUANTITY"), (depth, "DEPTH")):
        if type(value) is not int or value <= 0:
            raise ValueError(f"INVALID_{label}")
    if close_cents is not None and (type(close_cents) is not int or close_cents <= 0):
        raise ValueError("INVALID_CLOSE_CENTS")
    if limit_cents is not None and (type(limit_cents) not in (int, Fraction) or limit_cents <= 0):
        raise ValueError("INVALID_LIMIT_CENTS")
    return SIDE_SIGN[side]


def _missing_quote_reason(close_cents, limit_cents):
    if close_cents is None:
        return "MISSING_CLOSE_AND_LIMIT" if limit_cents is None else "MISSING_CLOSE"
    if limit_cents is None:
        return "MISSING_LIMIT"
    return None


def _walk(sign, quantity, close_cents, limit_cents, depth, first_depth):
    margin = sign * (limit_cents - close_cents)
    remaining = quantity
    levels = []
    notional = eligible_capacity = close_loss = 0

    for level in range(1, TIER_COUNT + 1):
        price = close_cents + sign * level
        available = first_depth if level == 1 else level * depth
        within_limit = level <= margin
        filled = min(remaining, available) if within_limit else 0
        remaining -= filled
        notional += price * filled
        close_loss += level * filled
        eligible_capacity += available if within_limit else 0
        levels.append({
            "level": level, "price_cents": price, "available": available,
            "filled": filled, "within_limit": within_limit,
        })

    filled = quantity - remaining
    eligible_levels = sum(row["within_limit"] for row in levels)
    levels_used = sum(row["filled"] > 0 for row in levels)
    if margin < 0:
        reason = "CLOSE_OUTSIDE_LIMIT"
    elif eligible_levels == 0:
        reason = "FIRST_LEVEL_OUTSIDE_LIMIT"
    elif remaining:
        reason = "DEPTH_EXHAUSTED" if eligible_levels == TIER_COUNT else "LIMIT_EXHAUSTED"
    else:
        reason = "FULL_AT_FIRST_LEVEL" if levels_used == 1 and levels[0]["filled"] else "FULL_AFTER_WALK"

    return {
        "status": "OK", "reason": reason, "filled": filled, "unfilled": remaining,
        "vwap_cents": Fraction(notional, filled) if filled else None,
        "notional_cents": notional, "fee_micro": FEE_MICRO_PER_CENT * notional,
        "close_loss_cents": close_loss, "best_loss_cents": close_loss - filled,
        "first_level_cents": filled, "baseline_within_limit": margin >= 0,
        "eligible_levels": eligible_levels, "eligible_capacity": eligible_capacity,
        "levels_used": levels_used, "levels": levels,
    }


def walk(side, quantity, close_cents, limit_cents, depth):
    """Распределяет заявки по уровням без выхода за лимит, цены и номинал в центах"""
    sign = _side_sign(side, quantity, close_cents, limit_cents, depth)
    if close_cents is None or limit_cents is None:
        return {
            "status": "UNKNOWN", "reason": _missing_quote_reason(close_cents, limit_cents),
            "filled": None, "unfilled": None, "vwap_cents": None,
            "notional_cents": None, "fee_micro": None, "close_loss_cents": None,
            "best_loss_cents": None, "first_level_cents": None, "baseline_within_limit": None,
            "eligible_levels": None, "eligible_capacity": None, "levels_used": None, "levels": [],
        }
    return _walk(sign, quantity, close_cents, limit_cents, depth, depth)


def _depth_result(status, reason, first_depth=None, vwap_cents=None, loss_cents_per_share=None,
                  previous_filled=None, previous_loss_cents_per_share=None):
    return {
        "status": status, "reason": reason, "first_depth": first_depth, "vwap_cents": vwap_cents,
        "loss_cents_per_share": loss_cents_per_share, "previous_filled": previous_filled,
        "previous_loss_cents_per_share": previous_loss_cents_per_share,
    }


def _loss_per_share(result):
    if result["filled"]:
        return Fraction(result["close_loss_cents"], result["filled"])
    return None


def minimum_first_depth(side, quantity, close_cents, limit_cents, depth, max_loss_cents: int | Fraction = 2):
    """Дает минимальный целый объем первого уровня при полном покрытии заявки

    Каждый из quantity лотов съедает один цент бюджета даже на первом уровне.
    Уровень i расходует дополнительно i-1 центов. Более дешевые дополнительные
    лоты дают максимум объема при заданном бюджете. Оставшийся объем достается
    первому уровню
    """
    sign = _side_sign(side, quantity, close_cents, limit_cents, depth)
    if type(max_loss_cents) not in (int, Fraction):
        raise ValueError("INVALID_MAX_LOSS_CENTS")
    if close_cents is None or limit_cents is None:
        return _depth_result("UNKNOWN", _missing_quote_reason(close_cents, limit_cents))

    margin = sign * (limit_cents - close_cents)
    if margin < 0:
        return _depth_result("INFEASIBLE", "CLOSE_OUTSIDE_LIMIT")
    if margin < 1:
        return _depth_result("INFEASIBLE", "FIRST_LEVEL_OUTSIDE_LIMIT")
    if max_loss_cents < 1:
        return _depth_result("INFEASIBLE", "MEAN_LOSS_BELOW_ONE_CENT")

    extra_budget = (max_loss_cents - 1) * quantity
    on_later_levels = 0
    for level in range(2, TIER_COUNT + 1):
        if level > margin:
            break
        extra_cost = level - 1
        shares = min(level * depth, quantity - on_later_levels, extra_budget // extra_cost)
        on_later_levels += shares
        extra_budget -= shares * extra_cost

    first_depth = quantity - on_later_levels
    result = _walk(sign, quantity, close_cents, limit_cents, depth, first_depth)
    prior = _walk(sign, quantity, close_cents, limit_cents, depth, first_depth - 1) if first_depth else None
    return _depth_result(
        "OK", "MINIMUM_SATISFIES_MEAN_LOSS", first_depth, result["vwap_cents"], _loss_per_share(result),
        prior["filled"] if prior else None, _loss_per_share(prior) if prior else None,
    )
