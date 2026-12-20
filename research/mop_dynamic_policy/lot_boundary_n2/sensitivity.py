"""Arithmetic of the accepted lot and purchase-reserve rules"""

from dataclasses import dataclass
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction as F
from math import inf, nextafter
from struct import pack

import numpy as np


ZERO = D(0)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def prices_at_signal(case):
    return {**case["reference_marks"], **case["holding_marks"]}


def target_shares(case, key, weight):
    return int(case["nav"] * weight / case["marks"][key])


@dataclass(frozen=True)
class Packet:
    raw: tuple
    reserved: D
    scale: D
    submitted: tuple


def packet(case, weights, nominal_orders):
    held, marks = case["held"], case["marks"]
    fee, band = case["fee"], case["band"]
    sales, buys = [], []
    for key in sorted(held.keys() | weights.keys()):
        mark = marks[key]
        quantity = D(target_shares(case, key, weights.get(key, ZERO))) - held.get(key, ZERO)
        if quantity < 0:
            limit = (mark * (1 - band)).quantize(D(".01"), rounding=ROUND_CEILING)
            sales.append((key, quantity, limit))
        elif quantity > 0:
            limit = (mark * (1 + band)).quantize(D(".01"), rounding=ROUND_FLOOR)
            buys.append((key, quantity, limit))
    reserved = sum((quantity * limit * (1 + fee) for _, quantity, limit in buys), ZERO)
    scale = min(D(1), case["cash"] / reserved) if reserved else D(1)
    reduced = [(key, D(int(quantity * scale)), limit) for key, quantity, limit in buys]
    expected = tuple(sales + [row for row in reduced if row[1]])
    observed = tuple(nominal_orders(weights, marks, held, case["nav"], case["cash"], fee, band))
    require(observed == expected, f'{case["model"]} {case["day"]}: cent limits or cash sizing differ')
    return Packet(tuple(sales + buys), reserved, scale, observed)


def allocation_verdict(case, weights):
    """Check weight constraints from the saved model without optimizing"""
    universe = tuple(case["universe"])
    ids = (*universe, *sorted(weights.keys() - set(universe)))
    nav, marks, held = case["nav"], case["marks"], case["held"]
    current = [held.get(key, ZERO) * marks[key] / nav for key in ids]
    target = [weights[key] for key in ids]
    limit = [D(".1")] * len(universe) + [ZERO] * (len(ids) - len(universe))
    caps = np.asarray(limit, dtype=float)
    values = np.asarray(target, dtype=float)
    source_fee = float(case["fee"]) * float(np.abs(values - np.asarray(current, dtype=float)).sum())
    capital = 1 - source_fee
    risky = float(values.sum())
    min_gross = capital - risky
    tol = 1e-9
    ledger = all(w.is_finite() and w >= 0 for w in target) and sum(target) <= 1
    verdict = []
    if (values > caps).any():
        verdict.append("hard_name_cap")
    if (values > caps * capital + tol).any():
        verdict.append("postfee_name_cap")
    if risky > 0.8 * capital + tol:
        verdict.append("postfee_risky_cap")
    require(min_gross > 1e-9 or verdict or not ledger,
            "The long-only cash floor no longer bounds all admissible scenario gross")
    # Use exact decimal target weights and rational pretrade weights for the literal constraints
    current_exact = [F(held.get(key, ZERO)) * F(marks[key]) / F(nav) for key in ids]
    exact_target = list(map(F, target))
    exact_capital = 1 - F(case["fee"]) * sum(abs(q - h) for q, h in zip(exact_target, current_exact, strict=True))
    exact_name_slack = min(F(cap) * exact_capital - q for cap, q in zip(limit, exact_target, strict=True))
    exact_risky_slack = F(4, 5) * exact_capital - sum(exact_target)
    return {
        "ledger": ledger,
        "allocation": ledger and not verdict,
        "allocation_reason": "|".join(verdict),
        "exact_postfee_name_min_slack": exact_name_slack,
        "exact_postfee_risky_slack": exact_risky_slack,
        "binary64_postfee_name_min_slack": float((caps * capital - values).min()),
        "binary64_postfee_risky_slack": 0.8 * capital - risky,
        "gross_lower_bound": min_gross,
    }


def decimal_bracket(case, key, cut, count):
    center = D(cut.numerator) / D(cut.denominator)
    mathematical_left = center if F(center) < cut else center.next_minus()
    guess = center
    if target_shares(case, key, guess) >= count:
        hi, lo = guess, guess.next_minus()
        while target_shares(case, key, lo) >= count:
            hi, lo = lo, lo.next_minus()
    else:
        lo, hi = guess, guess.next_plus()
        while target_shares(case, key, hi) < count:
            lo, hi = hi, hi.next_plus()
    require(lo.next_plus() == hi and
            (target_shares(case, key, lo), target_shares(case, key, hi)) == (count - 1, count),
            "Decimal transition does not straddle one integer")
    return {
        "decimal_nearest_to_rational": center,
        "decimal_nearest_lots": target_shares(case, key, center),
        "decimal_exact": F(center) == cut,
        "decimal_math_left": mathematical_left,
        "decimal_math_left_lots": target_shares(case, key, mathematical_left),
        "decimal_cut_lower": lo,
        "decimal_cut_upper": hi,
    }


def binary_bracket(case, key, cut, count):
    def size(value):
        return target_shares(case, key, D(str(value)))

    center = float(cut)
    if size(center) >= count:
        hi, lo = center, nextafter(center, -inf)
        while size(lo) >= count:
            hi, lo = lo, nextafter(lo, -inf)
    else:
        lo, hi = center, nextafter(center, inf)
        while size(hi) < count:
            lo, hi = hi, nextafter(hi, inf)
    require(lo >= 0 and nextafter(lo, inf) == hi and (size(lo), size(hi)) == (count - 1, count),
            "Binary64 transition does not straddle one integer")
    return lo, hi


def ulp_steps(before, after):
    return abs(int.from_bytes(pack(">d", float(before or ZERO)), "big") -
               int.from_bytes(pack(">d", float(after or ZERO)), "big"))


def order_differences(before, after):
    old = {key: (q, p) for key, q, p in before}
    new = {key: (q, p) for key, q, p in after}
    return [{"security_id": key, "before": old.get(key), "after": new.get(key)}
            for key in sorted(old.keys() | new.keys()) if old.get(key) != new.get(key)]


def focal(rows, key):
    return next((quantity for asset, quantity, _ in rows if asset == key), ZERO)
