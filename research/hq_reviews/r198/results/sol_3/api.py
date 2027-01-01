"""Денежные проводки закрытого шага TEST и восстановление свободной кассы"""

from fractions import Fraction

from r198 import feed


MAX_SUBSET_TRANSITIONS = 200_000


def _least_payment(claims, gap, total):
    """Минимальная сумма целых требований, покрывающая положительный дефицит"""
    items = sorted(claims.items())
    best = total, tuple(key for key, _ in items)
    if gap == total:
        return best
    for key, amount in items:
        if amount == gap:
            return amount, (key,)

    below = {0: ()}
    transitions = 0
    for key, amount in items:
        transitions += len(below)
        if transitions > MAX_SUBSET_TRANSITIONS:
            return None
        added = {}
        for subtotal, keys in below.items():
            value = subtotal + amount
            if value == gap:
                return value, (*keys, key)
            if gap < value < best[0]:
                best = value, (*keys, key)
            if value < gap and value not in below:
                added[value] = (*keys, key)
        below.update(added)
    return best


def _payment(amount, total):
    return {
        "status": "PASS",
        "feasible": True,
        "amount": amount,
        "fraction": feed.ratio(Fraction(amount, total)) if total else None,
        "reason": None if total else "no_remaining_claims",
    }


def _recovery(target, cash, remaining):
    gap = max(0, target - cash)
    total = sum(remaining.values())
    residual = max(0, gap - total)
    if residual:
        divisible = {
            "status": "PASS",
            "feasible": False,
            "amount": None,
            "fraction": None,
            "reason": "insufficient_claims",
        }
        indivisible = dict(divisible, keys=None, overpay=None)
    else:
        divisible = _payment(gap, total)
        best = _least_payment(remaining, gap, total) if gap else (0, ())
        if best is None:
            indivisible = {
                "status": "UNKNOWN",
                "feasible": True,
                "amount": None,
                "fraction": None,
                "keys": None,
                "overpay": None,
                "reason": "search_budget",
            }
        else:
            amount, keys = best
            indivisible = dict(_payment(amount, total), keys=list(keys), overpay=amount - gap)
    return {
        "target": target,
        "gap": gap,
        "residual": residual,
        "divisible": divisible,
        "indivisible": indivisible,
    }


def _validate(s):
    try:
        feed.validate(s)
    except (AttributeError, TypeError):
        # Проверка капитала в feed может использовать отметку до проверки среза
        feed.check_bar({key: s[key] for key in ("step", "active", "marks")}, s["step"])
        raise ValueError("STOP формат закрытия") from None


def liquidity(s):
    """Сверяет свободную кассу и требования HOLD, SALES и DONE"""
    try:
        _validate(s)
    except ValueError as exc:
        kind, _, reason = str(exc).partition(" ")
        if kind != "UNKNOWN":
            raise
        return {"status": kind, "reason": reason, "credited": None, "earned": None, "stages": None}

    start_cash = s["cash"]
    credited_claims = {key: value for key, value in s["claims"].items() if s["credits"][key]}
    credited = sum(credited_claims.values())
    earned_by_name = {
        name: quantity * s["dividends"][name] for name, quantity in s["old"].items()
    }
    carried = {key: value for key, value in s["claims"].items() if not s["credits"][key]}
    carried.update({
        f"{s['step']}/D/{name}": amount for name, amount in earned_by_name.items() if amount
    })

    stages = {}
    for stage in feed.STAGES:
        trades = feed.trades(s, stage)
        buy_net = sum(row["net"] for row in trades.values() if row["qty"] > 0)
        sales = {
            f"{s['step']}/S/{name}": row["net"]
            for name, row in trades.items()
            if row["qty"] < 0
        }
        before_credit = start_cash + buy_net
        cash = before_credit + credited
        remaining = carried | sales
        stages[stage] = {
            "start_cash": start_cash,
            "before_credit": before_credit,
            "cash": cash,
            "pending_sales": sum(sales.values()),
            "claims": sum(remaining.values()),
            "remaining_claims": remaining,
            "recovery": _recovery(start_cash, cash, remaining),
        }
    return {
        "status": "PASS",
        "credited": credited,
        "credited_claims": credited_claims,
        "earned": sum(earned_by_name.values()),
        "earned_by_name": earned_by_name,
        "stages": stages,
    }


def study():
    cases = {key: liquidity(s) for key, s in feed.cases()}
    known = [row["stages"] for row in cases.values() if row["status"] == "PASS"]
    summaries = {}
    for stage in feed.STAGES:
        recovery = [row[stage]["recovery"] for row in known]
        summaries[stage] = {
            "already_at_target": sum(row["gap"] == 0 for row in recovery),
            "restorable_with_payments": sum(row["gap"] > 0 and row["residual"] == 0 for row in recovery),
            "unreachable": sum(row["residual"] > 0 for row in recovery),
            "minimum_unknown": sum(row["indivisible"]["status"] == "UNKNOWN" for row in recovery),
            "max_residual": max((row["residual"] for row in recovery), default=None),
        }
    return {"cases": cases, "summary": {"unknown_inputs": len(cases) - len(known), "stages": summaries}}
