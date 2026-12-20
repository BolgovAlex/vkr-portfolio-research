"""A common proof-based rule for US whole-share targets"""

from fractions import Fraction as F
from math import floor


CASES = (
    ("separate", "exact"), ("separate", "binary64"),
    ("once", "exact"), ("once", "binary64"),
)


def choose(e):
    """Derive a target from the proof, with no tolerance around the integer walls"""
    if e.get("proof_status") != "CERTIFIED":
        return "UNKNOWN", None, e.get("reason") or "no_complete_certificate"
    known = tuple(e["lots"].get(case) for case in CASES)
    if any(type(q) is not int or q < 0 for q in known):
        return "UNKNOWN", None, "missing_or_invalid_lot_representation"
    for case, q in zip(CASES, known, strict=True):
        shares = e.get("shares_by_case", {}).get(case)
        if shares is not None and not q <= shares < q + 1:
            return "UNKNOWN", None, "exact_share_fraction_outside_certified_cell"

    if e["proven_hold"]:
        held = e["held"]
        exact_holds = [e.get("shares_by_case", {}).get(case) for case in CASES if case[1] == "exact"]
        if (held <= 0 or e["classification"] != "HOLD" or e["margin_min"] is None or
                e["margin_min"] <= 0 or known[0] != held or known[2] != held or
                any(shares != F(held) for shares in exact_holds)):
            return "UNKNOWN", None, "strict_hold_not_supported_at_the_exact_money_share"
        return "HOLD", held, "four_certificates_hold_the_same_current_position"

    if len(set(known)) != 1:
        return "UNKNOWN", None, "no_common_integer_cell_and_no_proven_hold"
    q = known[0]
    lower, upper = e.get("shares_lower"), e.get("shares_upper")
    if (lower is None) != (upper is None):
        return "UNKNOWN", None, "incomplete_share_interval"
    if lower is not None and not q <= lower <= upper < q + 1:
        return "UNKNOWN", None, "interval_outside_common_closed_open_cell"
    return "CELL", q, "all_four_certificate_lots_agree"


def floor_qty(target):
    """Exact wall-inclusive floor, never snap a near-integer quantity"""
    if target < 0:
        raise ValueError("A negative whole-share target is impermissible")
    return floor(target)


def sensitivity(e, quantity):
    lots = e["lots"]
    text = e["nominal_text"]
    by_interp = [(lots[method, "exact"], lots[method, "binary64"]) for method in ("separate", "once")]
    by_current = [(lots["separate", kind], lots["once", kind]) for kind in ("exact", "binary64")]
    reliable_equalities = [(v, lots[case]) for case, v in text.items() if v is not None and lots.get(case) is not None]
    return {
        "current_representation_changes_lot": int(any(a != b for a, b in by_interp)),
        "interpolation_changes_lot": int(any(a != b for a, b in by_current)),
        "text_changes_corresponding_lot": int(any(a != b for a, b in reliable_equalities)),
        "text_differs_from_rule": (int(any(value is not None and value != quantity for value in text.values()))
                                   if quantity is not None and reliable_equalities else None),
    }
