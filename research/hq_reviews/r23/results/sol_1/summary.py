"""Сводки объемов, задержек и проверка монотонности по общим снимкам"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from market import DELAYS, SYMBOLS, Order, Snapshot
from sweep import PRICE_UNITS


RATIO_GROUPS = ("LE_1", "GT_1_LE_2", "GT_2_LE_5", "GT_5", "UNAVAILABLE")
SUMMARY_FIELDS = ("axis", "group", "cases", "full", "partial", "reject", "unknown_depth",
                  "unknown_signal", "unknown_arrival", "more_than_one_level", "positive_visible_cases", "requested_shares",
                  "visible_shares_lower", "filled_shares_upper", "fill_fraction_lower",
                  "fill_fraction_upper", "mean_depth_cost_visible_usd")
TRANSITION_FIELDS = ("delay_ms", "paired_orders", "baseline_visible_positive", "positive_to_reject",
                     "baseline_reject", "reject_to_visible_positive", "both_exact")


@dataclass(frozen=True)
class Observation:
    order: Order
    arrival: Snapshot | None
    fill: dict
    used_levels: int

    @property
    def direction(self):
        return 1 if self.order.side == "BUY" else -1

    @property
    def visible(self):
        return self.fill["visible_shares"] or 0

    @property
    def best(self):
        if self.arrival is None or self.arrival.status != "OK":
            return None
        levels = self.arrival.asks if self.order.side == "BUY" else self.arrival.bids
        return levels[0]


def ratio_group(case):
    if case.best is None:
        return "UNAVAILABLE"
    quantity = case.order.shares
    best_volume = case.best[1]
    for multiple, name in zip((1, 2, 5), RATIO_GROUPS[:3], strict=True):
        if quantity <= multiple * best_volume:
            return name
    return "GT_5"


def best_admissible(case):
    return (case.fill["reason"] != "SIGNAL" and case.best is not None and case.order.limit_1e4 is not None
            and case.direction * (case.best[0] - case.order.limit_1e4) <= 0)


def aggregate(axis, group, cases):
    statuses = Counter(case.fill["status"] for case in cases)
    reasons = Counter(case.fill["reason"] for case in cases)
    requested = sum(case.order.shares for case in cases)
    lower = sum(case.visible for case in cases)
    upper = sum(case.order.shares if case.fill["status"] == "UNKNOWN" else case.visible for case in cases)
    positive = [case for case in cases if case.visible]
    depth_premium = sum((case.direction * (case.fill["gross_usd"]
                         - Fraction(case.visible * case.best[0], PRICE_UNITS))
                         for case in positive), Fraction(0))
    return {
        "axis": axis, "group": group, "cases": len(cases),
        "full": statuses["FULL"], "partial": statuses["PARTIAL"], "reject": statuses["REJECT"],
        "unknown_depth": reasons["DEPTH"], "unknown_signal": reasons["SIGNAL"], "unknown_arrival": reasons["ARRIVAL"],
        "more_than_one_level": sum(case.used_levels > 1 for case in cases),
        "positive_visible_cases": len(positive),
        "requested_shares": requested, "visible_shares_lower": lower, "filled_shares_upper": upper,
        "fill_fraction_lower": Fraction(lower, requested) if requested else None,
        "fill_fraction_upper": Fraction(upper, requested) if requested else None,
        "mean_depth_cost_visible_usd": depth_premium / len(positive) if positive else None,
    }


def summarize(observations):
    symbols, delays, ratios, inside = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for case in observations:
        group = ratio_group(case)
        symbols[case.order.symbol].append(case)
        delays[case.order.delay_ms].append(case)
        ratios[group].append(case)
        if best_admissible(case):
            inside[group].append(case)
    rows = [aggregate("TOTAL", "ALL", observations)]
    for axis, keys, groups in (
        ("SYMBOL", SYMBOLS, symbols), ("DELAY_MS", DELAYS, delays),
        ("Q_OVER_BEST", RATIO_GROUPS, ratios), ("Q_OVER_BEST_INSIDE_LIMIT", RATIO_GROUPS, inside),
    ):
        rows.extend(aggregate(axis, key, groups[key]) for key in keys)
    return rows


def delay_transitions(observations):
    orders = defaultdict(dict)
    for case in observations:
        orders[case.order.order_id][case.order.delay_ms] = case
    result = []
    for delay in DELAYS[1:]:
        pairs = [(order[0], order[delay]) for order in orders.values() if 0 in order and delay in order]
        result.append({
            "delay_ms": delay, "paired_orders": len(pairs),
            "baseline_visible_positive": sum(a.visible > 0 for a, _ in pairs),
            "positive_to_reject": sum(a.visible > 0 and b.fill["status"] == "REJECT" for a, b in pairs),
            "baseline_reject": sum(a.fill["status"] == "REJECT" for a, _ in pairs),
            "reject_to_visible_positive": sum(a.fill["status"] == "REJECT" and b.visible > 0 for a, b in pairs),
            "both_exact": sum(a.fill["status"] != "UNKNOWN" and b.fill["status"] != "UNKNOWN" for a, b in pairs),
        })
    return result


def monotonicity(observations):
    groups = defaultdict(list)
    for case in observations:
        if case.visible:
            order = case.order
            groups[(order.symbol, case.arrival.row, order.side, order.limit_1e4)].append(case)
    by_side = Counter(BUY=0, SELL=0)
    groups_checked, violations = 0, []
    for cases in groups.values():
        if len(cases) < 2:
            continue
        groups_checked += 1
        ordered = sorted(cases, key=lambda case: (case.order.shares, case.order.case_id))
        for small, large in combinations(ordered, 2):
            by_side[small.order.side] += 1
            difference = small.direction * (large.fill["vwap_usd"] - small.fill["vwap_usd"])
            if difference < 0 or (large.order.shares == small.order.shares and difference != 0):
                violations.append({"q1": small.order.case_id, "q2": large.order.case_id,
                                   "signed_difference_usd": str(difference)})
    return {
        "groups_checked": groups_checked, "pairs_checked": sum(by_side.values()),
        "pairs_by_side": dict(by_side), "violations": violations,
    }
