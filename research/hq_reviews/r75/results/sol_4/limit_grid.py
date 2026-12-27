"""Статическая сетка проверки лимитов на вымышленных ценах."""

from fractions import Fraction
from itertools import product


MARKS_CENTS = (200, 203, 1997, 2000, 20_000)
OFFSETS_CENTS = tuple(range(-5, 6))
SCALES = tuple(map(Fraction, ("1/2", "4/5", "1", "6/5", "3/2")))
DIRECTION = {"BUY": 1, "SELL": -1}
QUANTITY = 10
FEE_BP = 3
CAPITAL_USD = 100_000


def limit_cents(side: str, mark: int) -> int:
    if side == "BUY":
        return 21 * mark // 20
    if side == "SELL":
        return (19 * mark + 19) // 20
    raise ValueError(f"Unknown side: {side}")


def _signed_margin(side, mark, price):
    if side == "BUY":
        return 21 * mark - 20 * price
    return 20 * price - 19 * mark


def _quote(side, mark, price):
    direction = DIRECTION[side]
    limit = limit_cents(side, mark)
    offset = direction * (price - limit)
    accepts = offset <= 0

    gross = Fraction(QUANTITY * price, 100) if accepts else Fraction(0)
    fee = gross * FEE_BP / 10_000
    cash_change = -direction * gross - fee
    reference_value = Fraction(QUANTITY * mark, 100)
    net_cost = -cash_change - direction * reference_value if accepts else None

    return {
        "signal_cents": mark,
        "execution_cents": price,
        "limit_cents": limit,
        "adverse_offset_cents": offset,
        "margin_twentieths": _signed_margin(side, mark, price),
        "quote_adverse_bp": Fraction(10_000 * direction * (price - mark), mark),
        "accepts": accepts,
        "fee_usd": fee,
        "cash_change_usd": cash_change,
        "net_cost_usd": net_cost,
        "net_cost_pct_capital": net_cost * 100 / CAPITAL_USD if net_cost is not None else None,
    }


def _comparison(reference, scenario):
    reference_cost = reference["net_cost_usd"]
    scenario_cost = scenario["net_cost_usd"]
    cost_change = None
    if reference_cost is not None and scenario_cost is not None:
        cost_change = scenario_cost - reference_cost

    return {
        "changes_acceptance": reference["accepts"] != scenario["accepts"],
        "quote_delta_bp": scenario["quote_adverse_bp"] - reference["quote_adverse_bp"],
        "net_cost_delta_usd": cost_change,
        "net_cost_delta_pct_capital": cost_change * 100 / CAPITAL_USD
        if cost_change is not None else None,
    }


def _evaluate(side, mark, price, signal_scale, execution_scale):
    nominal = _quote(side, mark, price)
    exact_mark = mark * signal_scale
    exact_price = price * execution_scale
    projected_mark = round(exact_mark)
    common = _quote(side, projected_mark, round(price * signal_scale))
    scenario = _quote(side, projected_mark, round(exact_price))
    continuous_margin = _signed_margin(side, exact_mark, exact_price)
    return {
        "side": side,
        "signal_scale": signal_scale,
        "execution_scale": execution_scale,
        "scale_case": "EQUAL" if signal_scale == execution_scale else "DIFFERENT",
        "continuous_margin_twentieths": continuous_margin,
        "rounding_shift_twentieths": scenario["margin_twentieths"] - continuous_margin,
        "rounding_changes_acceptance": scenario["accepts"] != (continuous_margin >= 0),
        **{f"nominal_{key}": value for key, value in nominal.items()},
        **{f"common_{key}": value for key, value in common.items()},
        **{f"scenario_{key}": value for key, value in scenario.items()},
        **{f"vs_nominal_{key}": value for key, value in _comparison(nominal, scenario).items()},
        **{f"vs_common_{key}": value for key, value in _comparison(common, scenario).items()},
    }


def _grid_rows():
    for side, mark, offset, signal_scale, execution_scale in product(
        DIRECTION, MARKS_CENTS, OFFSETS_CENTS, SCALES, SCALES
    ):
        price = limit_cents(side, mark) + offset
        yield _evaluate(side, mark, price, signal_scale, execution_scale)


def _bound_fields(name, values):
    return {
        f"{name}_min": min(values, default=None),
        f"{name}_max": max(values, default=None),
    }


def _summarize(comparison, side, reference, rows):
    changes = [r for r in rows if r[f"vs_{reference}_changes_acceptance"]]
    to_refusal = sum(r[f"{reference}_accepts"] for r in changes)
    cost_deltas = [
        r[f"vs_{reference}_net_cost_delta_usd"]
        for r in rows if r[f"vs_{reference}_net_cost_delta_usd"] is not None
    ]
    return {
        "comparison": comparison,
        "side": side,
        "cases": len(rows),
        "reference_accepts": sum(r[f"{reference}_accepts"] for r in rows),
        "scenario_accepts": sum(r["scenario_accepts"] for r in rows),
        "switches": len(changes),
        "switch_share_pct": Fraction(100 * len(changes), len(rows)),
        "accept_to_refuse": to_refusal,
        "refuse_to_accept": len(changes) - to_refusal,
        "continuous_to_rounded_switches": sum(r["rounding_changes_acceptance"] for r in rows),
        "comparable_fills": len(cost_deltas),
        **_bound_fields("switch_reference_adverse_offset_cents", [
            r[f"{reference}_adverse_offset_cents"] for r in changes
        ]),
        **_bound_fields("switch_quote_delta_bp", [
            r[f"vs_{reference}_quote_delta_bp"] for r in changes
        ]),
        **_bound_fields("comparable_net_cost_delta_usd", cost_deltas),
    }


def _summaries(rows):
    summaries = []
    for side in DIRECTION:
        equal = [r for r in rows if r["side"] == side and r["scale_case"] == "EQUAL"]
        different = [r for r in rows if r["side"] == side and r["scale_case"] == "DIFFERENT"]
        nonunit_equal = [r for r in equal if r["signal_scale"] != 1]
        summaries.extend((
            _summarize("EQUAL_VS_IDENTITY", side, "nominal", equal),
            _summarize("NONUNIT_EQUAL_VS_IDENTITY", side, "nominal", nonunit_equal),
            _summarize("DIFFERENT_VS_IDENTITY", side, "nominal", different),
            _summarize("DIFFERENT_VS_COMMON_SIGNAL_SCALE", side, "common", different),
        ))
    return summaries


def _examples():
    # Последние шесть строк используют близкие шкалы вне сетки, чтобы показать касание при a != b
    cases = (
        ("BUY", 203, 213, "3/2", "3/2", "EQUAL_ACCEPT_TO_REFUSE"),
        ("BUY", 203, 214, "1/2", "1/2", "EQUAL_REFUSE_TO_ACCEPT"),
        ("SELL", 203, 193, "1/2", "1/2", "EQUAL_ACCEPT_TO_REFUSE"),
        ("SELL", 203, 192, "4/5", "4/5", "EQUAL_REFUSE_TO_ACCEPT"),
        ("BUY", 200, 205, "1/2", "4/5", "DIFFERENT_ACCEPT_TO_REFUSE"),
        ("BUY", 200, 211, "4/5", "1/2", "DIFFERENT_REFUSE_TO_ACCEPT"),
        ("SELL", 200, 190, "4/5", "1/2", "DIFFERENT_ACCEPT_TO_REFUSE"),
        ("SELL", 200, 185, "1/2", "4/5", "DIFFERENT_REFUSE_TO_ACCEPT"),
        ("BUY", 200, 208, "1/2", "1/2", "EQUAL_INSIDE"),
        ("BUY", 200, 210, "1/2", "1/2", "EQUAL_TOUCH"),
        ("BUY", 200, 212, "1/2", "1/2", "EQUAL_OUTSIDE"),
        ("SELL", 200, 192, "1/2", "1/2", "EQUAL_INSIDE"),
        ("SELL", 200, 190, "1/2", "1/2", "EQUAL_TOUCH"),
        ("SELL", 200, 188, "1/2", "1/2", "EQUAL_OUTSIDE"),
        ("BUY", 200, 207, "1", "101/100", "CLOSE_SCALES_INSIDE"),
        ("BUY", 200, 208, "1", "101/100", "CLOSE_SCALES_TOUCH"),
        ("BUY", 200, 209, "1", "101/100", "CLOSE_SCALES_OUTSIDE"),
        ("SELL", 200, 189, "1", "101/100", "CLOSE_SCALES_INSIDE"),
        ("SELL", 200, 188, "1", "101/100", "CLOSE_SCALES_TOUCH"),
        ("SELL", 200, 187, "1", "101/100", "CLOSE_SCALES_OUTSIDE"),
    )
    for side, mark, price, signal, execution, example in cases:
        yield {
            "example": example,
            "in_grid": not example.startswith("CLOSE_SCALES"),
            **_evaluate(side, mark, price, Fraction(signal), Fraction(execution)),
        }


def _serialize(row):
    return {key: str(value) if isinstance(value, Fraction) else value for key, value in row.items()}


def limit_grid() -> dict:
    """Возвращает точные строки для CSV без записи на диск."""
    rows = list(_grid_rows())
    summaries = [_serialize(row) for row in _summaries(rows)]
    return {
        "summary": {
            "scope": "SYNTHETIC_ONLY",
            "marks_cents": list(MARKS_CENTS),
            "offsets_from_nominal_limit_cents": list(OFFSETS_CENTS),
            "scales": list(map(str, SCALES)),
            "rounding": "NEAREST_EVEN_CENT",
            "quantity": QUANTITY,
            "fee_bp": FEE_BP,
            "capital_usd": CAPITAL_USD,
            "grid_cases": len(rows),
            "comparisons": summaries,
        },
        "rows": {
            "limit_grid.csv": [_serialize(row) for row in rows],
            "limit_grid_summary.csv": summaries,
            "limit_grid_examples.csv": [_serialize(row) for row in _examples()],
        },
    }
