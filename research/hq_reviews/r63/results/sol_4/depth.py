"""Границы сохранения объема на искусственном пятиуровневом стакане"""

from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


LADDER_PATH = Path(__file__).resolve().parents[3] / "r62/results/sol_4/ladder.py"
spec = spec_from_file_location("r63_fixed_r62_ladder", LADDER_PATH)
if spec is None or spec.loader is None:
    raise ImportError("Недоступен закрепленный расчет пятиуровневого стакана")
ladder = module_from_spec(spec)
spec.loader.exec_module(ladder)

MODEL_ORDER = ("B", "H", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
SCOPES = (
    ("B", ("B",)), ("H", ("H",)), ("M", ("M",)),
    ("B-H", ("B", "H")), ("H-M", ("H", "M")), ("B-M", ("B", "M")),
    ("ALL", MODEL_ORDER),
)
MAX_DEPTH = 100
CENT_MICRO = 10_000
EXAMPLE_SECURITY = "CUSIP.278642103"
EXAMPLE_DATE = "2020-04-01"


def _key(row):
    return "/".join(row[field] for field in ("date", "model", "security_id"))


def _side(order):
    return "buy" if order["order"] > 0 else "sell"


def _order_bounds(order):
    """Решает min(Q, d T) = f, где T - сумма номеров доступных уровней"""
    quantity, filled = abs(order["order"]), abs(order["fill"])
    side = _side(order)
    sign = ladder.SIDE_SIGN[side]
    margin = sign * (order["limit_cents"] - order["close_cents"])
    levels = min(ladder.TIER_COUNT, max(0, margin))
    capacity_at_one = levels * (levels + 1) // 2

    required, upper = None, MAX_DEPTH
    if capacity_at_one:
        if filled == quantity:
            required = (quantity + capacity_at_one - 1) // capacity_at_one
        elif filled and filled % capacity_at_one == 0:
            required = upper = filled // capacity_at_one
    elif filled == 0:
        required = 1

    feasible = required is not None and required <= MAX_DEPTH
    return {
        "key": _key(order), "model": order["model"], "signal": order["signal"],
        "date": order["date"], "security_id": order["security_id"], "side": side,
        "close_cents": order["close_cents"], "limit_cents": order["limit_cents"],
        "submitted_shares": quantity, "recorded_filled_shares": filled,
        "margin_cents": margin, "eligible_levels": levels, "capacity_at_d1_shares": capacity_at_one,
        "status": "OK" if feasible else "STOP",
        "required_depth_before_grid_cap": required,
        "min_matching_depth": required if feasible else None,
        "max_matching_depth": min(upper, MAX_DEPTH) if feasible else None,
        "filled_one_depth_before": min(quantity, (required - 1) * capacity_at_one)
        if feasible and required is not None and required > 1 else None,
    }


def _scope_bounds(order_bounds, scope, models):
    selected = [row for row in order_bounds if row["model"] in models]
    lower, upper = 1, MAX_DEPTH
    lower_witness, upper_witness, blocked, reason = None, None, None, None
    for row in selected:
        if row["status"] == "STOP":
            blocked = row["key"]
            reason = "VOLUME_NEVER_MATCHED" if row["required_depth_before_grid_cap"] is None else "REQUIRED_DEPTH_ABOVE_100"
            break
        if row["min_matching_depth"] > lower:
            lower, lower_witness = row["min_matching_depth"], row["key"]
        if row["max_matching_depth"] < upper:
            upper, upper_witness = row["max_matching_depth"], row["key"]
        if lower > upper:
            blocked, reason = row["key"], "DISJOINT_MATCHING_INTERVALS"
            break

    return {
        "scope": scope, "orders": len(selected), "status": "OK" if blocked is None else "STOP",
        "min_matching_depth": lower if blocked is None else None,
        "max_matching_depth": upper if blocked is None else None,
        "lower_witness": lower_witness, "upper_witness": upper_witness, "blocking_key": blocked,
        "reason": reason,
    }


def _order_at_depth(order, depth):
    side = _side(order)
    sign, quantity = ladder.SIDE_SIGN[side], abs(order["order"])
    base_fill = abs(order["fill"])
    walked = ladder.walk(side, quantity, order["close_cents"], order["limit_cents"], depth)
    filled = walked["filled"]
    slippage = walked["close_loss_cents"]
    fee_change = sign * ladder.FEE_MICRO_PER_CENT * slippage
    return {
        "depth": depth, "model": order["model"], "signal": order["signal"], "date": order["date"],
        "security_id": order["security_id"], "side": side, "close_cents": order["close_cents"],
        "limit_cents": order["limit_cents"], "submitted_shares": quantity, "recorded_filled_shares": base_fill,
        "eligible_capacity_shares": walked["eligible_capacity"], "filled_shares": filled,
        "unfilled_vs_submission_shares": quantity - filled,
        "shortfall_vs_recorded_shares": max(0, base_fill - filled),
        "extra_vs_recorded_shares": max(0, filled - base_fill), "comparable": filled == base_fill,
        "vwap_cents": str(walked["vwap_cents"]) if filled else None,
        "slippage_cents_per_filled_share": str(Fraction(slippage, filled)) if filled else None,
        "slippage_cents": slippage, "notional_cents": walked["notional_cents"],
        "fee_micro": walked["fee_micro"], "fee_change_vs_same_fill_close_micro": fee_change,
        "additional_cost_micro": CENT_MICRO * slippage + fee_change,
    }


def _book_at_depth(rows, model, depth):
    book = [row for row in rows if row["model"] == model]
    comparable = all(row["comparable"] for row in book)
    totals = {
        label: sum(row[label] for row in book)
        for label in ("submitted_shares", "recorded_filled_shares", "filled_shares", "unfilled_vs_submission_shares",
                      "shortfall_vs_recorded_shares", "extra_vs_recorded_shares", "additional_cost_micro")
    }
    by_side = {
        f"{side}_{label}": sum(row[label] for row in book if row["side"] == side)
        for side in ("buy", "sell")
        for label in ("filled_shares", "slippage_cents", "notional_cents", "fee_micro",
                      "fee_change_vs_same_fill_close_micro", "additional_cost_micro")
    }
    return {
        "depth": depth, "model": model, "orders": len(book), "comparable": comparable,
        "matching_orders": sum(row["comparable"] for row in book), **totals, **by_side,
        "cash_value_adjustment_micro": -totals["additional_cost_micro"] if comparable else None,
    }


def _pair_at_depth(books, depth, lhs, rhs):
    left, right = books[lhs], books[rhs]
    comparable = left["comparable"] and right["comparable"]
    difference = left["additional_cost_micro"] - right["additional_cost_micro"]
    return {
        "depth": depth, "pair": f"{lhs}-{rhs}", "comparable": comparable,
        "left_shortfall_vs_recorded_shares": left["shortfall_vs_recorded_shares"],
        "right_shortfall_vs_recorded_shares": right["shortfall_vs_recorded_shares"],
        "left_extra_vs_recorded_shares": left["extra_vs_recorded_shares"],
        "right_extra_vs_recorded_shares": right["extra_vs_recorded_shares"],
        "left_additional_cost_micro": left["additional_cost_micro"],
        "right_additional_cost_micro": right["additional_cost_micro"],
        "cash_gap_adjustment_micro": -difference if comparable else None,
    }


def depth_analysis(orders):
    """Строит интервалы аналитически и оценивает стоимость на сетке d от 1 до 100"""
    ordered = sorted(orders, key=_key)
    per_order = [_order_bounds(row) for row in ordered]
    per_scope = [_scope_bounds(per_order, scope, scope_models) for scope, scope_models in SCOPES]
    joint = per_scope[-1]
    book_curve, pair_curve, example = [], [], []
    for depth in range(1, MAX_DEPTH + 1):
        fills = [_order_at_depth(row, depth) for row in ordered]
        books = {model: _book_at_depth(fills, model, depth) for model in MODEL_ORDER}
        book_curve.extend(books.values())
        pair_curve.extend(_pair_at_depth(books, depth, lhs, rhs) for lhs, rhs in PAIRS)
        example.extend(row for row in fills if (row["date"], row["security_id"]) == (EXAMPLE_DATE, EXAMPLE_SECURITY))

    example_bounds = [row for row in per_order if (row["date"], row["security_id"]) == (EXAMPLE_DATE, EXAMPLE_SECURITY)]
    example_summary = {
        "security_id": EXAMPLE_SECURITY, "date": EXAMPLE_DATE,
        "min_by_model": {row["model"]: row["min_matching_depth"] for row in example_bounds},
        "snapshots": [row for row in example if row["depth"] in (4, 14, 21, 22, 100)],
    } if example else None
    issues = [{
        "key": joint["blocking_key"],
        "reason": joint["reason"],
    }] if joint["status"] != "OK" else []
    return {
        "status": joint["status"], "issues": issues,
        "summary": {
            "minimum_common_depth": joint["min_matching_depth"],
            "maximum_common_depth": joint["max_matching_depth"],
            "by_scope": {row["scope"]: row for row in per_scope},
            "example": example_summary, "observed_depth": "UNKNOWN",
        },
        "rows": {
            "depth_order_bounds.csv": per_order, "depth_scope_bounds.csv": per_scope,
            "depth_book_curve.csv": book_curve, "depth_pair_curve.csv": pair_curve, "depth_example.csv": example,
        },
    }


def depth_svg(result):
    """Рисует объем и стоимость отдельно для каждой модели на примере EU"""
    rows = result["rows"]["depth_example.csv"]
    if not rows:
        return """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="96">
<text x="20" y="52" font-family="sans-serif" font-size="16">Пример EU вне доступного участка</text>
</svg>
"""

    names = {row["model"] for row in rows}
    maximum_x = 35
    shown = [row for row in rows if row["depth"] <= maximum_x]
    max_quantity = max(row["recorded_filled_shares"] for row in shown)
    max_cost = max(row["additional_cost_micro"] for row in shown)
    color_by_model = {"B": "#19489d", "H": "#a64b13", "M": "#087669"}
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 650" role="img" aria-labelledby="title description">',
        '<title id="title">EU, CUSIP.278642103, 1 апреля 2020 года</title>',
        '<desc id="description">Две панели искусственного стакана показывают исполненный объем и стоимость по каждой из трех моделей</desc>',
        '<rect width="960" height="650" fill="white"/>',
        '<g font-family="system-ui, sans-serif" fill="#162137">',
        '<text x="45" y="39" font-size="26" font-weight="700">EU, CUSIP.278642103, 1 апреля 2020 года</text>',
        '<text x="45" y="65" font-size="16">Искусственный стакан, пять уровней по d, 2d, 3d, 4d и 5d акций</text>',
    ]

    def x(depth):
        return 95 + (depth - 1) * 810 / (maximum_x - 1)

    charts = (
        (113, 289, max_quantity * 1.1, "Исполнено, акций", "filled_shares", (0, 100, 200, 300), 1),
        (361, 537, max_cost * 1.14, "Дополнительная стоимость, USD", "additional_cost_micro", (0, 3, 6, 9, 12), 1_000_000),
    )
    for top, bottom, bound, label, field, ticks, tick_multiplier in charts:
        parts.append(f'<text x="45" y="{top - 13}" font-size="17" font-weight="600">{label}</text>')

        def y(value):
            return bottom - (bottom - top) * value / max(1, bound)

        for tick in ticks:
            if tick * tick_multiplier > bound:
                continue
            tick_y = y(tick * tick_multiplier)
            parts.append(f'<path d="M95 {tick_y:.2f}H905" stroke="#dce4ef"/>')
            parts.append(f'<text x="79" y="{tick_y + 5:.2f}" text-anchor="end" font-size="14">{tick}</text>')

        if "B" in names:
            threshold = next((row["depth"] for row in shown if row["model"] == "B" and row["comparable"]), None)
            if threshold is not None:
                parts.append(f'<path d="M{x(threshold):.2f} {top}V{bottom}" stroke="#7285a4" stroke-dasharray="4 5"/>')
                if field == "filled_shares":
                    parts.append(f'<text x="{x(threshold)+9:.2f}" y="{top+13}" font-size="13">B полное исполнение с d={threshold}</text>')

        parts.append(f'<path d="M95 {top}V{bottom}H905" fill="none" stroke="#7285a4"/>')
        for model in MODEL_ORDER:
            line = [row for row in shown if row["model"] == model]
            color = color_by_model[model]
            for first, last in zip(line, line[1:]):
                dash = '' if first["comparable"] and last["comparable"] else ' stroke-dasharray="5 5"'
                parts.append(
                    f'<path d="M{x(first["depth"]):.2f} {y(first[field]):.2f}L{x(last["depth"]):.2f} {y(last[field]):.2f}" '
                    f'stroke="{color}" stroke-width="2.8"{dash}/>'
                )
            if field == "filled_shares" and line:
                terminal = line[-1]
                offset = 12 if model == "H" else (-6 if model == "M" else 4)
                parts.append(
                    f'<text x="913" y="{y(terminal[field]) + offset:.2f}" font-size="13" fill="{color}">'
                    f'{terminal["filled_shares"]}</text>'
                )
        for tick in (1, 4, 10, 14, 22, 30, 35):
            parts.append(f'<text x="{x(tick):.2f}" y="{bottom+21}" text-anchor="middle" font-size="13">{tick}</text>')

    parts.append('<text x="500" y="585" text-anchor="middle" font-size="15">Глубина первого уровня d, акций</text>')
    for i, model in enumerate(MODEL_ORDER):
        legend_x = 95 + i * 87
        parts.append(f'<path d="M{legend_x} 614h22" stroke="{color_by_model[model]}" stroke-width="3"/>')
        parts.append(f'<text x="{legend_x + 30}" y="619" font-size="14">{model}</text>')
    parts.append('<text x="360" y="619" font-size="14">Штрихом показан участок с расхождением объемов</text>')
    parts.extend(("</g>", "</svg>"))
    return "\n".join(parts) + "\n"
