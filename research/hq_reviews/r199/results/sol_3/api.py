"""Минимальный взнос до исполнения очереди покупок TEST"""

from fractions import Fraction
from math import ceil

from r199 import feed


def funding(s, r, x):
    """Взнос для любого исполнения очереди x и независимой переоценки на ±r б.п."""
    try:
        worst = feed.evaluate(s, r, x)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != "UNKNOWN":
            raise
        return {
            "status": status,
            "reason": reason,
            "deposit": None,
            "cash_gap": None,
            "binding": None,
            "reserve": None,
            "free": None,
        }

    cash_gap = max(0, -worst["free"])
    risk = {
        name: Fraction(-margin, feed.DEN * (4 if name == "TOTAL" else 1))
        for name, margin in worst["margins"].items()
    }
    risk_gap = max(Fraction(0), *risk.values())
    exact_gap = max(Fraction(cash_gap), risk_gap)
    deposit = ceil(exact_gap / feed.CENT) * feed.CENT
    constraints = {"CASH": cash_gap, **risk}
    binding = sorted(
        name for name, gap in constraints.items() if exact_gap > 0 and gap == exact_gap
    )
    cent_binding = sorted(
        name for name, gap in constraints.items() if deposit and gap > deposit - feed.CENT
    )
    return {
        "status": "PASS",
        "deposit": deposit,
        "cash_gap": cash_gap,
        "binding": binding,
        "reserve": worst["reserve"],
        "free": worst["free"] + deposit,
        "risk_gap": feed.ratio(risk_gap),
        "exact_gap": feed.ratio(exact_gap),
        "rounding": feed.ratio(deposit - exact_gap),
        "cent_binding": cent_binding,
    }


def _summarize(rows):
    known = [
        row for row in rows if row["status"] == row["empty"]["status"] == "PASS"
    ]
    return {
        "cases": len(rows),
        "unknown": len(rows) - len(known),
        "full_needs_deposit": sum(row["deposit"] > 0 for row in known),
        "empty_needs_deposit": sum(row["empty"]["deposit"] > 0 for row in known),
        "more_due_to_buys": sum(row["additional_deposit"] > 0 for row in known),
        "cash_gap_cases": sum(row["cash_gap"] > 0 for row in known),
        "max_full_deposit": max((row["deposit"] for row in known), default=None),
        "max_additional_deposit": max((row["additional_deposit"] for row in known), default=None),
    }


def study():
    cases = {}
    groups = {}
    for key, s, r in feed.cases():
        full = funding(s, r, feed.initial(s))
        empty = funding(s, r, {})
        additional = None
        if full["status"] == empty["status"] == "PASS":
            additional = full["deposit"] - empty["deposit"]
        row = dict(full, empty=empty, additional_deposit=additional)
        cases[key] = row
        groups.setdefault(str(r), []).append(row)
    summary = {radius: _summarize(rows) for radius, rows in groups.items()}
    return {"cases": cases, "summary": {"by_radius": summary}}
