"""Общий расчет трех частей Sol 4 на переданных строках"""

from fractions import Fraction

from frontier import frontiers
from inputs import prepare
from order_limits import order_limits
from stress import (
    MAX_BP,
    PAIRS,
    execution_groups,
    key_rate_rows,
    keywise_results,
    uniform_results,
)


def analyze(order_rows, account_rows, batch_rows):
    """Проверяет исходные строки и вычисляет границы цены при фиксированных объемах"""
    prepared = prepare(order_rows, account_rows, batch_rows)
    orders = prepared.pop("orders")
    initial_nav = prepared["initial_nav"]
    end_nav = prepared["end_nav"]

    limits = order_limits(orders)
    groups = execution_groups(orders)
    price_cap = min((group["cap_bp"] for group in groups.values()), default=None)

    radii = {0, 1, 5, 10, 25, 50, 66, MAX_BP}
    radii.update(group["cap_bp"] for group in groups.values() if group["cap_bp"] <= MAX_BP)
    ordered_radii = sorted(radii)
    uniform = uniform_results(groups, initial_nav, end_nav, ordered_radii)
    keywise = keywise_results(groups, initial_nav, end_nav, ordered_radii)
    frontier = frontiers(groups, end_nav)

    first_order_cap = limits["summary"]["first_boundary_bp"]
    if first_order_cap is not None and Fraction(first_order_cap) != price_cap:
        raise ArithmeticError("Первый порог заявок расходится с общим порогом цены")
    at_max = {
        row["pair"]: row for row in keywise["keywise_bounds.csv"] if row["radius_bp"] == MAX_BP
    }
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        base_gap = end_nav[left] - end_nav[right]
        if base_gap == 0:
            continue
        reduction = "min" if base_gap > 0 else "max"
        advantage = "max" if base_gap > 0 else "min"
        evidence = frontier["summary"][pair]
        if (at_max[pair][f"{reduction}_gap_micro"], at_max[pair][f"{advantage}_gap_micro"]) != (
            evidence["gap_at_max_reduction_100_micro"], evidence["gap_at_max_advantage_100_micro"]
        ):
            raise ArithmeticError(f"Границы разности расходятся {pair}")

    return {
        "summary": {
            **prepared,
            "filled_key_count": len(groups),
            "uniform_limit_bp": price_cap,
            "order_limits": limits["summary"],
            "frontiers": frontier["summary"],
            "analysis_scope": "FIXED_QUANTITIES_PLAN_CLOSE",
            "cash_feasibility": "UNKNOWN",
            "actual_execution_and_order_book": "UNKNOWN",
            "post_limit_package_path": "UNKNOWN",
            "new_execution_and_recalculation": "STOP",
        },
        "rows": {
            **limits["rows"],
            "key_rates.csv": key_rate_rows(groups),
            **uniform,
            **keywise,
            **frontier["rows"],
        },
    }
