"""Точные проверки цены относительно лимита из TRANSFER_PROTOCOL R80"""

from fractions import Fraction
from math import ceil, floor
from typing import Literal, TypedDict


SHIFTS_BP = (0, 1, 10, 100)
BPS_PER_UNIT = 10_000

BaseStatus = Literal["PASS", "INITIAL_REFUSAL", "UNKNOWN"]
ScenarioStatus = Literal["PASS", "INITIAL_REFUSAL", "NEW_REFUSAL", "UNKNOWN"]


class Scenario(TypedDict):
    price_cents: int | None
    raw_rounded_cents: int | None
    status: ScenarioStatus
    reason: str | None


class SideCase(TypedDict):
    limit_cents: int | None
    base_status: BaseStatus
    headroom_bp: Fraction | None
    quote_step_bp: Fraction | None
    signal_move_bp: Fraction | None
    grid: dict[int, Scenario]
    first_grid_refusal_bp: int | None
    touch_bp: Fraction | None
    first_integer_refusal_bp: int | None
    touch: Scenario | None
    next_adverse_tick_bp: Fraction | None
    next_adverse_tick: Scenario | None


def _scenario(
    limit: int | None,
    close: int | None,
    direction: int,
    base_status: BaseStatus,
    shift_bp: int | Fraction,
) -> Scenario:
    if close is None:
        reason = "MISSING_MARK_AND_CLOSE" if limit is None else "MISSING_CLOSE"
        return {
            "price_cents": None,
            "raw_rounded_cents": None,
            "status": "UNKNOWN",
            "reason": reason,
        }

    shifted = close * (1 + direction * Fraction(shift_bp, BPS_PER_UNIT))
    rounded = ceil(shifted) if direction > 0 else floor(shifted)
    price = rounded if rounded > 0 else None
    reason = "MISSING_MARK" if limit is None else None
    if price is None:
        reason = "NONPOSITIVE_SCENARIO_PRICE"

    status: ScenarioStatus = base_status
    if base_status == "PASS":
        assert limit is not None
        if price is None or direction * (price - limit) > 0:
            status = "NEW_REFUSAL"

    return {
        "price_cents": price,
        "raw_rounded_cents": rounded,
        "status": status,
        "reason": reason,
    }


def side_case(mark: int | None, close: int | None, side: str) -> SideCase:
    """Вычисляет условную допустимость цены для одной стороны и одного ключа"""
    if side not in ("buy", "sell"):
        raise ValueError(f"Неизвестная сторона {side}")
    for value in (mark, close):
        if value is not None and (type(value) is not int or value <= 0):
            raise ValueError("Известная цена должна быть положительным целым числом центов")

    direction = 1 if side == "buy" else -1
    limit = None
    if mark is not None:
        limit = floor(Fraction(105 * mark, 100)) if direction > 0 else ceil(Fraction(95 * mark, 100))

    base_status: BaseStatus = "UNKNOWN"
    headroom = None
    signal_move = None
    quote_step = Fraction(BPS_PER_UNIT, close) if close is not None else None
    if mark is not None and close is not None:
        assert limit is not None and quote_step is not None
        headroom = direction * (limit - close) * quote_step
        signal_move = Fraction(BPS_PER_UNIT * (close - mark), mark)
        base_status = "PASS" if headroom >= 0 else "INITIAL_REFUSAL"

    grid = {shift: _scenario(limit, close, direction, base_status, shift) for shift in SHIFTS_BP}
    result: SideCase = {
        "limit_cents": limit,
        "base_status": base_status,
        "headroom_bp": headroom,
        "quote_step_bp": quote_step,
        "signal_move_bp": signal_move,
        "grid": grid,
        "first_grid_refusal_bp": next(
            (shift for shift, observation in grid.items() if observation["status"] == "NEW_REFUSAL"),
            None,
        ),
        "touch_bp": None,
        "first_integer_refusal_bp": None,
        "touch": None,
        "next_adverse_tick_bp": None,
        "next_adverse_tick": None,
    }
    if base_status == "PASS":
        assert headroom is not None and quote_step is not None
        # На границе цена равна лимиту, при любом положительном превышении округление выводит за него
        next_tick = headroom + quote_step
        result["touch_bp"] = headroom
        result["first_integer_refusal_bp"] = floor(headroom) + 1
        result["touch"] = _scenario(limit, close, direction, base_status, headroom)
        result["next_adverse_tick_bp"] = next_tick
        result["next_adverse_tick"] = _scenario(limit, close, direction, base_status, next_tick)
    return result
