from collections import defaultdict
from fractions import Fraction
from statistics import median


G_FIELDS = (
    "case", "trade_side", "size_vs_first", "status", "orders", "unknown_orders",
    "known_orders", "requested_shares", "known_requested_shares", "known_filled_shares",
    "fill_share", "orders_with_fill", "full_orders", "partial_orders", "refused_orders",
    "refusal_share", "bps_filled_orders", "arrival_base_usd", "gross_usd", "move_usd",
    "spread_usd", "depth_usd", "fee_usd", "walk_usd", "all_in_usd", "slippage_weighted_bps",
    "depth_weighted_bps", "slippage_median_bps", "slippage_p95_bps", "depth_median_bps",
    "depth_p95_bps", "scope",
)

_MONEY_FIELDS = ("gross_usd", "move_usd", "spread_usd", "depth_usd", "fee_usd")


def usd_text(value: Fraction | int | None) -> str:
    """Показать точную десятичную сумму без экспоненты или UNKNOWN"""
    if value is None:
        return "UNKNOWN"
    if not isinstance(value, (Fraction, int)):
        raise TypeError("USD amount must be exact")

    amount = Fraction(value)
    rest = amount.denominator
    twos = fives = 0
    while rest % 2 == 0:
        twos += 1
        rest //= 2
    while rest % 5 == 0:
        fives += 1
        rest //= 5
    if rest != 1:
        raise ValueError("USD amount has a nonterminating decimal expansion")

    places = max(twos, fives)
    if not places:
        return str(amount.numerator)
    sign = "-" if amount.numerator < 0 else ""
    scaled = abs(amount.numerator) * 2 ** (places - twos) * 5 ** (places - fives)
    digits = str(scaled).zfill(places + 1)
    return f"{sign}{digits[:-places]}.{digits[-places:]}"


def _size_vs_first(requested, top_qty):
    if top_qty is None:
        return "UNKNOWN"
    if requested < top_qty:
        return "LT"
    if requested == top_qty:
        return "EQ"
    return "GT"


def _ratio(numerator, denominator):
    return str(Fraction(numerator, denominator)) if denominator else "UNDEFINED"


def _quantiles(filled_metrics, field):
    if not filled_metrics:
        return "UNDEFINED", "UNDEFINED"
    values = sorted(Fraction(metrics[field]) for metrics in filled_metrics)
    rank = (95 * len(values) + 99) // 100
    return str(median(values)), str(values[rank - 1])


def _summarize_group(key, orders):
    case, trade_side, size_vs_first = key
    known = []
    filled = []
    requested_shares = sum(abs(order["change"]) for order in orders)
    known_requested_shares = known_filled_shares = full_orders = 0

    for order in orders:
        metrics = order["metrics"]
        if metrics["status"] == "UNKNOWN":
            continue
        if metrics["status"] != "OK":
            raise ValueError(f"Unsupported per-order status: {metrics['status']}")
        change, quantity = order["change"], metrics["signed_qty"]
        if not isinstance(quantity, int) or quantity * change < 0 or abs(quantity) > abs(change):
            raise ValueError("Executed quantity is inconsistent with requested change")

        known.append(metrics)
        known_requested_shares += abs(change)
        known_filled_shares += abs(quantity)
        full_orders += quantity == change
        if quantity:
            filled.append(metrics)

    unknown_orders = len(orders) - len(known)
    refused_orders = len(known) - len(filled)
    status = "UNKNOWN" if not known else "PARTIAL" if unknown_orders else "OK"
    money = {field: sum((metrics[field] for metrics in known), Fraction(0)) for field in _MONEY_FIELDS}
    arrival_base = sum((metrics["arrival_base_usd"] for metrics in filled), Fraction(0))
    walk = money["spread_usd"] + money["depth_usd"]
    all_in = money["move_usd"] + walk + money["fee_usd"]
    slippage_median, slippage_p95 = _quantiles(filled, "slippage_bps")
    depth_median, depth_p95 = _quantiles(filled, "depth_bps")

    return {
        "case": case,
        "trade_side": trade_side,
        "size_vs_first": size_vs_first,
        "status": status,
        "orders": len(orders),
        "unknown_orders": unknown_orders,
        "known_orders": len(known),
        "requested_shares": requested_shares,
        "known_requested_shares": known_requested_shares,
        "known_filled_shares": known_filled_shares,
        "fill_share": _ratio(known_filled_shares, known_requested_shares),
        "orders_with_fill": len(filled),
        "full_orders": full_orders,
        "partial_orders": len(filled) - full_orders,
        "refused_orders": refused_orders,
        "refusal_share": _ratio(refused_orders, len(known)),
        "bps_filled_orders": len(filled),
        "arrival_base_usd": usd_text(arrival_base if known else None),
        **{field: usd_text(money[field] if known else None) for field in _MONEY_FIELDS},
        "walk_usd": usd_text(walk if known else None),
        "all_in_usd": usd_text(all_in if known else None),
        "slippage_weighted_bps": _ratio(walk * 10_000, arrival_base),
        "depth_weighted_bps": _ratio(money["depth_usd"] * 10_000, arrival_base),
        "slippage_median_bps": slippage_median,
        "slippage_p95_bps": slippage_p95,
        "depth_median_bps": depth_median,
        "depth_p95_bps": depth_p95,
        "scope": "SYNTHETIC_ONLY",
    }


def summarize(reports):
    """Сводка по сценарию, стороне и размеру относительно первого уровня"""
    groups = defaultdict(list)
    for report in reports:
        change = report["change"]
        if not isinstance(change, int) or not change:
            raise ValueError("Requested change must be a nonzero integer")
        side = "BUY" if change > 0 else "SELL"
        size = _size_vs_first(abs(change), report["metrics"]["top_qty"])
        groups[(report["case"], side, size)].append(report)
    return [_summarize_group(key, groups[key]) for key in sorted(groups)]
