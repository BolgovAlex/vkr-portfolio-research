"""Иллюстрации точных половин и повторного смещения на вымышленных ценах"""

from fractions import Fraction

from adapter import BP, process
from rounding import binary_price, binary_scale


DATE = "2030-01-03"
SCOPE = "SYNTHETIC_ONLY"


def request(cents, scale, phase="close"):
    return {"op": "price", "regime": 0, "phase": phase, "date": DATE, "scale": scale, "cents": cents}


def example():
    call = request(5, "7/10")
    return {"request": call, "response": process(call)}


def edge_cases():
    rows = []
    for case, cents, scale, donor in (
        ("HALF_DOWN_TO_EVEN", 5, "1/2", "0.5"),
        ("HALF_UP_TO_EVEN", 3, "1/2", "0.5"),
        ("HALF_TO_ZERO_STOP", 1, "1/2", "0.5"),
        ("BINARY_NEAR_HALF", 5, "7/10", "0.7"),
        ("IDENTITY", 5, "1", "1"),
        ("MISSING_SOURCE", None, "1", "1"),
    ):
        result = process(request(cents, scale))
        smooth = Fraction(scale) * cents if cents is not None else None
        binary_raw = binary_rounded = None
        if cents is not None:
            value = binary_scale(donor, "1", "1")
            binary_raw, binary_rounded = binary_price(cents, value)
        rows.append({
            "scope": SCOPE,
            "case": case,
            "source_cents": cents,
            "scale": scale,
            "exact_unrounded_cents": smooth,
            "diagnostic_round_even_cents": round(smooth) if smooth is not None else None,
            "adapter_status": result["status"],
            "adapter_reason": result.get("reason"),
            "admitted_cents": result.get("cents"),
            "shift_bp_from_source": result.get("shift_bp"),
            "binary64_unrounded_cents": repr(binary_raw) if binary_raw is not None else None,
            "binary64_rounded_cents": binary_rounded,
        })
    return rows


def double_scaling():
    cases = (
        ("BUY", 1000, "6/5", 1300),
        ("SELL", 200, "3/4", 140),
    )
    rows = []
    for side, source, scale, limit in cases:
        once = process(request(source, scale, phase="close")).get("cents")
        if type(once) is not int:
            raise ArithmeticError("Первое преобразование вымышленной цены не дало центы")
        twice = process(request(once, scale, phase="execution")).get("cents")
        if type(twice) is not int:
            raise ArithmeticError("Повторное преобразование вымышленной цены не дало центы")
        direction = 1 if side == "BUY" else -1
        rows.append({
            "scope": SCOPE,
            "side": side,
            "source_cents": source,
            "scale": scale,
            "limit_cents": limit,
            "scaled_once_cents": once,
            "scaled_twice_cents": twice,
            "once_shift_bp_from_source": Fraction(BP * (once - source), source),
            "twice_shift_bp_from_source": Fraction(BP * (twice - source), source),
            "once_limit_condition": "ELIGIBLE" if direction * (limit - once) >= 0 else "LIMIT_FAIL",
            "twice_limit_condition": "ELIGIBLE" if direction * (limit - twice) >= 0 else "LIMIT_FAIL",
            "actual_execution": "UNKNOWN",
        })
    return rows
