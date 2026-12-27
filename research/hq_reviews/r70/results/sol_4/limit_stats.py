"""Расстояния до лимита, границы касания и описательные веса отдельных стартов"""

from collections import defaultdict
from fractions import Fraction
from statistics import median

from archive_execution import BP


THRESHOLDS = (1, 10, 100)
SIDES = ("BUY", "SELL")


def ratio(num, denom):
    return Fraction(num, denom) if denom else None


def scope_statistics(orders):
    """Три полосы вокруг лимита и единый знаменатель исполненного номинала"""
    fills = [row for row in orders if row["filled"] is not None]
    distances = [row["headroom_bp"] for row in fills]
    nominal = sum(row["nominal_usd"] for row in fills)
    common = {
        "submitted_orders": len(orders),
        "recorded_fills": len(fills),
        "no_fill_row": len(orders) - len(fills),
        "other_book_context_only": sum(row["reference_status"] == "OTHER_BOOK_CONTEXT_ONLY" for row in orders),
        "known_model_prices": len(distances),
        "min_headroom_bp": min(distances, default=None),
        "median_headroom_bp": median(distances) if distances else None,
        "known_executed_nominal_usd": nominal,
    }
    result = []
    for threshold in THRESHOLDS:
        near = [row for row in fills if row["headroom_bp"] <= threshold]
        near_nominal = sum(row["nominal_usd"] for row in near)
        largest = max(near, key=lambda row: row["nominal_usd"], default=None)
        largest_nominal = largest["nominal_usd"] if largest else None
        result.append({
            **common,
            "threshold_bp": threshold,
            "near_recorded_fills": len(near),
            "near_executed_nominal_usd": near_nominal,
            "near_share_of_fills": ratio(len(near), len(fills)),
            "near_share_of_filled_nominal": ratio(near_nominal, nominal),
            "largest_near_trade": "|".join(str(largest[field]) for field in
                                          ("model", "execution", "security_id", "side")) if largest else None,
            "largest_near_trade_nominal_usd": largest_nominal,
            "largest_share_of_near_nominal": ratio(largest_nominal, near_nominal) if largest_nominal is not None else None,
            "near_nominal_share_without_largest_near_trade": (
                ratio(near_nominal - largest_nominal, nominal - largest_nominal)
                if largest_nominal is not None else None
            ),
        })
    return result


def weight_years(stats):
    """Сравнивает равные веса годов с весами их номинала или числа исполнений"""
    panels = defaultdict(list)
    for row in stats:
        panels[row["model"], row["side"], row["threshold_bp"]].append(row)
    result = []
    for (model, side, threshold), panel in sorted(panels.items()):
        panel.sort(key=lambda row: row["year"])
        known = [row for row in panel if row["near_share_of_filled_nominal"] is not None]
        total_nominal = sum(row["known_executed_nominal_usd"] for row in panel)
        total_fills = sum(row["recorded_fills"] for row in panel)
        result.append({
            "model": model,
            "side": side,
            "threshold_bp": threshold,
            "starts_in_scope": len(panel),
            "starts_with_known_nominal": len(known),
            "equal_start_near_nominal_share": (
                ratio(sum(row["near_share_of_filled_nominal"] for row in known), len(known))
                if len(known) == len(panel) else None
            ),
            "pooled_near_nominal_share": ratio(sum(row["near_executed_nominal_usd"] for row in panel), total_nominal),
            "equal_start_near_fill_share": (
                ratio(sum(row["near_share_of_fills"] for row in known), len(known))
                if len(known) == len(panel) else None
            ),
            "pooled_near_fill_share": ratio(sum(row["near_recorded_fills"] for row in panel), total_fills),
            "start_nominal_weights": "|".join(
                f"{row['year']}={ratio(row['known_executed_nominal_usd'], total_nominal)}" for row in panel
            ) if total_nominal else None,
        })
    return result


def binding_orders(executions):
    eligible = [row for row in executions if row["headroom_bp"] is not None]
    boundary = min((row["headroom_bp"] for row in eligible), default=None)
    if boundary is None:
        return None, []
    rows = []
    for row in eligible:
        if row["headroom_bp"] != boundary:
            continue
        direction = 1 if row["side"] == "BUY" else -1
        exact_price = row["model_price_usd"] * (1 + direction * Fraction(boundary, BP))
        if exact_price != row["limit_usd"]:
            raise ArithmeticError("Цена при касании не совпала с исходным лимитом")
        rows.append({
            "year": row["year"],
            "model": row["model"],
            "signal": row["signal"],
            "execution": row["execution"],
            "security_id": row["security_id"],
            "side": row["side"],
            "filled": row["filled"],
            "model_price_usd": row["model_price_usd"],
            "limit_usd": row["limit_usd"],
            "first_common_boundary_bp": boundary,
            "first_common_boundary_pct": boundary / 100,
            "price_at_boundary_usd": exact_price,
            "price_condition_at_boundary": "ELIGIBLE",
            "price_condition_strictly_above_boundary": "LIMIT_FAIL",
            "actual_execution": "UNKNOWN",
            "after_package_change": "UNKNOWN",
        })
    return boundary, rows


def analyze_limits(execution, initial, calendars):
    by_year = {year: [] for year, _ in initial}
    by_scope = {(year, scope_model, side): [] for year, model in initial
                for scope_model in (model, "ALL") for side in (*SIDES, "ALL")}
    for row in execution:
        year = row["year"]
        by_year[year].append(row)
        for model in (row["model"], "ALL"):
            for side in (row["side"], "ALL"):
                by_scope[year, model, side].append(row)

    stats = [{"year": year, "model": model, "side": side, **row}
             for (year, model, side), orders in sorted(by_scope.items())
             for row in scope_statistics(orders)]

    summary = {}
    bindings = []
    for year, orders in sorted(by_year.items()):
        boundary, year_rows = binding_orders(orders)
        bindings.extend(year_rows)
        start, end = calendars[year, "H"][0], calendars[year, "H"][-1]
        summary[str(year)] = {
            "first_date": start,
            "last_date": end,
            "submitted_orders": len(orders),
            "recorded_fills": sum(row["fill_record"] == "PRESENT" for row in orders),
            "no_fill_row": sum(row["fill_record"] == "ABSENT" for row in orders),
            "unmatched_with_other_book_context": sum(
                row["reference_status"] == "OTHER_BOOK_CONTEXT_ONLY" for row in orders
            ),
            "first_common_boundary_bp": boundary,
            "binding_rows": len(year_rows),
        }

    commissions = []
    for (year, model), start_nav in sorted(initial.items()):
        for side in SIDES:
            orders = by_scope[year, model, side]
            known = [row for row in orders if row["filled"] is not None]
            nominal = sum(row["nominal_usd"] for row in known)
            fee = sum(row["fee_usd"] for row in known)
            commissions.append({
                "year": year,
                "model": model,
                "side": side,
                "initial_nav_usd": start_nav,
                "recorded_fills": len(known),
                "known_executed_nominal_usd": nominal,
                "recorded_fee_usd": fee,
                "recorded_fee_pct_initial": ratio(fee * 100, start_nav),
            })
    return {
        "summary": summary,
        "rows": {
            "headroom.csv": stats,
            "year_weights.csv": weight_years(stats),
            "year_limits.csv": bindings,
            "commissions.csv": commissions,
        },
    }
