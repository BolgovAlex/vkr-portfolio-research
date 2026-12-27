"""Вымышленные состояния и границы целого лота"""

from fractions import Fraction
from math import ceil, floor

from adapter import MICRO_PER_CENT, process


IDS = ("TEST_B", "TEST_A")


def request(regime, today, scale, held, marks, **extra):
    return dict(op="signal", model="B", regime=regime, signal=today, ids=list(IDS), held=held,
                marks_cents=marks, scale=scale, scope="SYNTHETIC_ONLY", **extra)


def signal_cases():
    cases = {}
    for mode, name, scales, quote_rows, holdings in (
        (1, "rising", ("1", "6/5", "3/2"), ((200, 100, 50), (240, 120, 60), (300, 150, 75)),
         ({"TEST_B": 4}, {"TEST_A": 3, "TEST_X": 2}, {"TEST_B": 2, "TEST_X": 2})),
        (2, "falling", ("1", "4/5", "1/2"), ((200, 100, 50), (160, 80, 40), (100, 50, 25)),
         ({"TEST_B": 3, "TEST_X": 1}, {"TEST_A": 2}, {})),
    ):
        for i, (scale, quotes, held) in enumerate(zip(scales, quote_rows, holdings, strict=True), start=1):
            marks = dict(zip((*IDS, "TEST_X"), quotes, strict=True))
            cases[f"{name}_{i}"] = request(mode, f"2030-01-0{i}", scale, held, marks)
    held = {"TEST_B": 2, "TEST_X": 1}
    complete = {"TEST_B": 200, "TEST_A": 100, "TEST_X": 50, "TEST_UNUSED": None}
    cases["exit_refused"] = request(0, "2030-02-01", "3/2", held, complete)
    cases["exit_already_filled"] = request(0, "2030-02-01", "3/2", {"TEST_B": 2}, complete)
    cases["missing_exit_mark"] = request(0, "2030-02-01", "3/2", held, {**complete, "TEST_X": None})
    cases["missing_active_mark"] = request(0, "2030-02-01", "1", {}, {"TEST_B": 200})
    cases["rounded_to_zero"] = request(0, "2030-02-01", "1/2", {}, {"TEST_B": 200, "TEST_A": 0})
    cases["future_low"] = request(0, "2030-02-01", "3/2", held, complete, future_marks_cents={"TEST_B": 1, "TEST_X": 1})
    cases["future_high"] = request(0, "2030-02-01", "3/2", held, complete, future_marks_cents={"TEST_B": 900, "TEST_X": 999})
    return {name: dict(request=case, response=process(case)) for name, case in cases.items()}


def lot_bounds(weight: Fraction, capital_micro: int, price_cents: int) -> dict:
    """Лот и точные целочисленные границы при фиксированном втором аргументе"""
    if not 0 < weight <= 1 or type(capital_micro) is not int or capital_micro < 0:
        raise ValueError("нужны положительная доля до единицы и неотрицательный капитал")
    if type(price_cents) is not int or price_cents <= 0:
        raise ValueError("цена должна быть положительным целым числом центов")
    price_micro = price_cents * MICRO_PER_CENT
    weighted_capital = weight * capital_micro
    quota = weighted_capital / price_micro
    lot = floor(quota)
    return dict(
        weight=weight, capital_micro=capital_micro, price_cents=price_cents, quota_shares=quota, lot=lot,
        capital_min_micro=ceil(lot * price_micro / weight),
        capital_max_micro=ceil((lot + 1) * price_micro / weight) - 1,
        price_min_cents=floor(weighted_capital / ((lot + 1) * MICRO_PER_CENT)) + 1,
        price_max_cents=floor(weighted_capital / (lot * MICRO_PER_CENT)) if lot else None,
    )


def lot_cases():
    cases = (
        ("cash_base", "1", 100, 80, 5, 0, 10_000_000),
        ("cash_up", "2", 100, 80, 5, 0, 10_000_000),
        ("cash_down", "1/2", 100, 80, 5, 0, 10_000_000),
        ("rounding_base", "1", 5, 3, 1, 5, 0),
        ("common_scale", "2", 5, 3, 1, 5, 0),
        ("rounding_break", "3/2", 5, 3, 1, 5, 0),
        ("zero_lot", "1", 100, 20, 0, 1, 0),
    )
    weight = Fraction(1, 2)
    result = []
    for name, scale_text, a, b, held_a, held_b, cash in cases:
        scale = Fraction(scale_text)
        raw_a, raw_b = a * scale, b * scale
        cents_a, cents_b = round(raw_a), round(raw_b)
        stock_micro = MICRO_PER_CENT * (held_a * cents_a + held_b * cents_b)
        capital_micro = stock_micro + cash
        raw_capital = MICRO_PER_CENT * (held_a * raw_a + held_b * raw_b) + cash
        raw_quota = weight * raw_capital / (raw_a * MICRO_PER_CENT)
        result.append(dict(
            scope="SYNTHETIC_ONLY", case=name, scale=scale, held_a=held_a, held_b=held_b, cash_micro=cash,
            stock_micro=stock_micro, price_a_before_rounding_cents=raw_a, price_b_before_rounding_cents=raw_b,
            price_b_cents=cents_b, unrounded_quota_shares=raw_quota, unrounded_lot=floor(raw_quota),
            **lot_bounds(weight, capital_micro, cents_a),
        ))
    return result
