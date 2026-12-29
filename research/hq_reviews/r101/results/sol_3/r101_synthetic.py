"""Изолированная проверка чисел акций и ранее начисленных требований"""

import re
from copy import deepcopy
from fractions import Fraction

from r101_registry import InputIssue, require, stamp


def _synthetic_id(code):
    return isinstance(code, str) and re.fullmatch(r"CUSIP\.ZZ[0-9]{7}", code) is not None


def _nonnegative(value):
    return type(value) is int and value >= 0


def step(state, action):
    """Одно учебное действие на собственной копии состояния"""
    retained = deepcopy(state)
    kind, sid = action.get("kind"), action.get("security_id")
    try:
        require(state.get("synthetic") is True and action.get("synthetic") is True
                and all(_synthetic_id(k) for k in state["positions"])
                and all(_synthetic_id(r["security_id"]) for r in state["claims"]) and _synthetic_id(sid),
                "synthetic", sid, "SYNTHETIC_ISOLATION_REQUIRED")
        on = stamp(action.get("date"), "synthetic", kind)
        previous = stamp(state.get("through"), "synthetic", "through")
        require(on >= previous, "synthetic", kind, "ACTION_BEFORE_STATE")
        qty = state["positions"].get(sid, 0)
        require(_nonnegative(qty), "synthetic", sid, "INVALID_POSITION")
        if kind == "ACCRUE":
            rate = action.get("rate_micro")
            require(_nonnegative(rate), "synthetic", sid, "NOMINAL_REQUIRED", "UNKNOWN")
            due = stamp(action.get("payable_on"), "synthetic", sid)
            require(due >= on, "synthetic", sid, "PAYABLE_PRECEDES_ORIGIN")
            claim_id = action.get("claim_id")
            require(bool(claim_id) and all(r["claim_id"] != claim_id for r in state["claims"]),
                    "synthetic", sid, "DUPLICATE_OR_MISSING_CLAIM_ID")
            if qty > 0:
                retained["claims"].append({
                    "claim_id": claim_id, "security_id": sid, "origin": on,
                    "amount_micro": qty * rate, "payable_on": due, "actual_available_at": None,
                })
        elif kind == "SELL":
            sold = action.get("quantity")
            require(_nonnegative(sold) and sold <= qty, "synthetic", sid, "INVALID_SALE_QUANTITY")
            retained["positions"][sid] = qty - sold
        elif kind == "SPLIT":
            a, b = action.get("numerator"), action.get("denominator")
            require(_nonnegative(a) and _nonnegative(b) and min(a, b) > 0, "synthetic", sid,
                    "SPLIT_RATIO_REQUIRED", "UNKNOWN")
            changed = qty * Fraction(a, b)
            require(changed.denominator == 1, "synthetic", sid, "CASH_IN_LIEU_TERMS_REQUIRED", "UNKNOWN")
            retained["positions"][sid] = int(changed)
        elif kind == "DELIST":
            reason = "DELISTING_AMOUNT_UNKNOWN" if action.get("amount_micro") is None else "DELISTING_TERMS_REQUIRED"
            raise InputIssue("synthetic", sid, reason, "UNKNOWN")
        else:
            raise InputIssue("synthetic", sid, "UNSUPPORTED_ACTION")
    except InputIssue as error:
        return {"status": error.record["status"], "reason": error.record["reason"], "state": deepcopy(state)}
    retained["through"] = on
    return {"status": "OK", "reason": "", "state": retained}


def examples():
    sid = "CUSIP.ZZ0000001"
    initial = {"synthetic": True, "positions": {sid: 8}, "claims": [], "through": "2020-12-29"}
    context = {"synthetic": True, "security_id": sid}
    first = step(initial, {**context, "kind": "ACCRUE", "date": "2020-12-30", "rate_micro": 250_000,
                           "claim_id": "TRAINING-1", "payable_on": "2021-01-04"})
    base = first["state"]
    cases = (
        ("SALE_AFTER_ACCRUAL", {"kind": "SELL", "quantity": 8}),
        ("SPLIT_WITH_OPEN_RIGHT", {"kind": "SPLIT", "numerator": 3, "denominator": 2}),
        ("DELISTING_WITHOUT_AMOUNT", {"kind": "DELIST", "amount_micro": None}),
    )
    out = []
    for case, action in cases:
        answer = step(base, {**context, "date": "2020-12-31", **action})
        after = answer["state"]
        out.append({
            "case": case, "status": answer["status"], "reason": answer["reason"],
            "quantity_before": base["positions"][sid], "quantity_after": after["positions"][sid],
            "right_before_micro": sum(c["amount_micro"] for c in base["claims"]),
            "right_after_micro": sum(c["amount_micro"] for c in after["claims"]),
            "payable_on": base["claims"][0]["payable_on"], "actual_available_at": None,
        })
    return out
