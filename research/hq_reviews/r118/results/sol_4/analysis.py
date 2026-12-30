"""Подсчет покрытия и границ для общих цен сохраненных книг."""

from collections import Counter, defaultdict
from fractions import Fraction

from api import nominal_pass
from panel import AUGUST_PRIOR, REPLACED, Order
from sensitivity import Boundary

UNKNOWN = "UNKNOWN"
BUDGETS = (1, 10, 100)
KINDS = ("ANY", "ADVERSE", "FAVORABLE")
type Bounded = tuple[Order, Boundary]


def _kind(boundary):
    return "ADVERSE" if boundary.adverse else "FAVORABLE"


def _boundary_record(bound):
    if bound is None:
        return {
            "move_kind": UNKNOWN, "direction": UNKNOWN, "threshold_bp": None,
            "threshold_strict": None, "first_step_cents": None, "first_step_bp": None,
        }
    return {
        "move_kind": _kind(bound), "direction": bound.direction, "threshold_bp": bound.bp,
        "threshold_strict": bound.adverse, "first_step_cents": bound.step_cents,
        "first_step_bp": bound.tick_bp,
    }


def order_record(order):
    return {
        "year": order.year, "model": order.model, "signal": order.signal, "execution": order.execution,
        "issue": order.issue, "active": order.active, "cohort": order.cohort,
        "sent_shares": order.sent, "limit_usd": order.limit,
        "signal_scope": "ACTIVE" if order.active else "OUTSIDE_SELECTED_SCOPE",
        "signal_r80_usd": order.signal_r80, "same_signal_date_s04_usd": order.signal_s04,
        "next_r80_usd": order.r80_price, "next_s04_usd": order.s04_price,
        "r80_ok": order.r80_ok, "s04_ok": order.s04_ok,
        "fill_row": "ABSENT" if order.fill_qty is None else "RECORDED_CONDITIONAL_FILL",
        "filled_shares": order.fill_qty, "recorded_fill_usd": order.fill_price,
        **_boundary_record(order.boundary),
    }


def _extreme(order, bound):
    return {
        "year": order.year, "issue": order.issue, "model": order.model, "signal": order.signal,
        "execution": order.execution, "cohort": order.cohort, "sent_shares": order.sent,
        "price_usd": order.r80_price, "limit_usd": order.limit,
        **_boundary_record(bound),
    }


def common_thresholds(orders):
    grouped = defaultdict(list)
    for order in orders:
        grouped[order.key].append(order)
    result = []
    for (year, execution, issue), group in sorted(grouped.items()):
        prices = {order.r80_price for order in group}
        if len(prices) != 1:
            raise ValueError("STOP разные исходные цены на одном ключе книг")
        price = next(iter(prices))
        if price is None:
            continue
        for direction in ("UP", "DOWN"):
            candidates = [
                (order, order.boundary) for order in group
                if order.boundary is not None and order.boundary.direction == direction
            ]
            if not candidates:
                continue
            bounds = [bound for _, bound in candidates]
            head = min(bounds, key=lambda bound: (bound.bp, bound.adverse))
            cents = min((bound.step_cents for bound in bounds if bound.step_cents is not None), default=None)
            sign = 1 if direction == "UP" else -1
            at_step = []
            if cents is not None:
                shifted = price + sign * Fraction(cents, 100)
                at_step = [
                    order.model for order in group
                    if nominal_pass(order.sent, order.limit, shifted) != order.r80_ok
                ]
                if not at_step:
                    raise ValueError("STOP шаг общей цены не изменил ни одной проверки")
            result.append({
                "year": year, "execution": execution, "issue": issue, "direction": direction,
                "cohort": group[0].cohort, "base_usd": price, "orders_on_key": len(group),
                "directional_orders": len(bounds), "first_threshold_bp": head.bp,
                "first_threshold_strict": head.adverse,
                "threshold_equality_changes_orders": sum(bound.bp == head.bp and not bound.adverse for bound in bounds),
                "first_step_cents": cents, "first_signed_step_cents": None if cents is None else sign * cents,
                "first_step_changed_orders": len(at_step), "first_step_books": "|".join(sorted(at_step)),
            })
    return result


def _universes(orders):
    return {
        "ALL": orders,
        "REGULAR_SIGNALS": [order for order in orders if order.cohort not in (REPLACED, AUGUST_PRIOR)],
        REPLACED: [order for order in orders if order.cohort == REPLACED],
        AUGUST_PRIOR: [order for order in orders if order.cohort == AUGUST_PRIOR],
    }


def _eligible(orders, kind):
    candidates: list[Bounded] = []
    for order in orders:
        bound = order.boundary
        if bound is not None and (kind == "ANY" or _kind(bound) == kind):
            candidates.append((order, bound))
    return candidates


def bands(orders):
    rows = []
    for universe, population in _universes(orders).items():
        for kind in KINDS:
            eligible = _eligible(population, kind)
            for budget in BUDGETS:
                strict = [order.key for order, bound in eligible if bound.adverse and bound.within(budget)]
                weak = [order.key for order, bound in eligible if not bound.adverse and bound.within(budget)]
                on_tick = [
                    order.key for order, bound in eligible if bound.tick_bp is not None and bound.tick_bp <= budget
                ]
                rows.append({
                    "universe": universe, "move_kind": kind, "budget_bp": budget,
                    "orders_with_threshold": len(eligible), "keys_with_threshold": len({order.key for order, _ in eligible}),
                    "eligible_orders": len(strict) + len(weak), "eligible_keys": len(set(strict) | set(weak)),
                    "strict_orders": len(strict), "strict_keys": len(set(strict)),
                    "nonstrict_orders": len(weak), "nonstrict_keys": len(set(weak)),
                    "strict_boundary_equals_budget": sum(bound.bp == budget and bound.adverse for _, bound in eligible),
                    "nonstrict_boundary_equals_budget": sum(bound.bp == budget and not bound.adverse for _, bound in eligible),
                    "cent_grid_orders": len(on_tick), "cent_grid_keys": len(set(on_tick)),
                })
    return rows


def _by_order(item):
    order, bound = item
    return order.key, order.model, bound.direction


def extrema(orders):
    result = {}
    for name, population in _universes(orders).items():
        scopes = {}
        for kind in KINDS:
            edges = _eligible(population, kind)
            on_tick = [item for item in edges if item[1].step_cents is not None]
            continuous = min(edges, key=lambda item: (item[1].bp, item[1].adverse, _by_order(item)), default=None)
            smallest_tick = min(on_tick, key=lambda item: (item[1].step_cents, item[1].bp, _by_order(item)), default=None)
            scopes[kind] = {
                "smallest_continuous_boundary": None if continuous is None else _extreme(*continuous),
                "smallest_whole_cent_step": None if smallest_tick is None else _extreme(*smallest_tick),
            }
        result[name] = scopes
    return result


def _available_pair(rows, first, second):
    pairs = Counter()
    for row in rows:
        a, b = row[first], row[second]
        if a is not None and b is not None:
            pairs["equal" if a == b else "distinct"] += 1
        elif a is not None:
            pairs["r80_only"] += 1
        elif b is not None:
            pairs["s04_only"] += 1
        else:
            pairs["neither"] += 1
    return {name: pairs[name] for name in ("equal", "distinct", "r80_only", "s04_only", "neither")}


def coverage_summary(rows):
    groups = {"ALL": rows}
    for entry in ("REGULAR_ACTIVE", "OTHER_PRIOR", REPLACED, AUGUST_PRIOR):
        groups[entry] = [row for row in rows if row["cohort"] == entry]
    return {
        name: {
            "keys": len(group), "active_keys": sum(row["active"] for row in group),
            "signals_within_scope": _available_pair(
                [row for row in group if row["active"]], "r80_signal_usd", "s04_same_signal_date_usd"
            ),
            "next_session": _available_pair(group, "r80_next_usd", "s04_next_usd"),
        }
        for name, group in groups.items()
    }


def submission_summary(orders):
    groups = _universes(orders)
    groups["OUTSIDE_SELECTED"] = [order for order in orders if not order.active]
    groups["SELECTED"] = [order for order in orders if order.active]
    missing = [order for order in orders if order.fill_qty is None]
    groups["ABSENT_FILL_ROW"] = missing
    for year in (2019, 2020, 2021):
        groups[f"YEAR_{year}"] = [order for order in orders if order.year == year]
    return {
        name: {
            "orders": len(group), "keys": len({order.key for order in group}),
            "buys": sum(order.sent > 0 for order in group), "sells": sum(order.sent < 0 for order in group),
            "r80_signal_available": sum(order.signal_r80 is not None for order in group),
            "s04_signal_date_quote_available": sum(order.signal_s04 is not None for order in group),
            "r80_next_price_available": sum(order.r80_price is not None for order in group),
            "s04_next_price_available": sum(order.s04_price is not None for order in group),
            "same_known_next_price": sum(order.r80_price is not None and order.r80_price == order.s04_price for order in group),
            "both_pass_limit": sum(order.r80_ok is True and order.s04_ok is True for order in group),
            "both_fail_limit": sum(order.r80_ok is False and order.s04_ok is False for order in group),
            "paired_fill_rows": sum(order.fill_qty is not None for order in group),
            "absent_fill_rows": sum(order.fill_qty is None for order in group),
            "paired_equal_signed_quantity": sum(order.fill_qty == order.sent for order in group),
            "paired_price_matches_both": sum(
                order.fill_price is not None and order.fill_price == order.r80_price == order.s04_price for order in group
            ),
        }
        for name, group in groups.items()
    }
