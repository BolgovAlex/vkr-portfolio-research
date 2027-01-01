"""Внешний взнос и снижение оценки прежних требований учебного счета"""

from r195 import feed

GROUPS = ("D", "S", "ALL")


def _claim_totals(claims):
    totals = {"D": 0, "S": 0}
    for key, amount in claims.items():
        totals[key.split("/", 2)[1]] += amount
    totals["ALL"] = totals["D"] + totals["S"]
    return totals


def _deposit(nav, required_nav):
    missing = max(0, required_nav - nav)
    return ((missing + feed.CENT - 1) // feed.CENT) * feed.CENT


def _loss(nav, required_nav, total):
    if nav < required_nav:
        first_loss, status = 0, "INITIAL_BREACH"
    elif nav - required_nav < total:
        first_loss, status = nav - required_nav + 1, "REACHABLE"
    else:
        first_loss, status = None, "UNREACHABLE"
    return {
        "total": total,
        "deposit_at_full_loss": _deposit(nav - total, required_nav),
        "first_loss": first_loss,
        "first_loss_status": status,
    }


def _unknown(reason, cash=None, totals=None):
    return {
        "status": "UNKNOWN",
        "reason": reason,
        "deposit": None,
        "exit_ok": None,
        "credited_cash": None if totals is None else cash + totals["ALL"],
        "loss": {
            group: {
                "total": None if totals is None else totals[group],
                "deposit_at_full_loss": None,
                "first_loss": None,
                "first_loss_status": "UNKNOWN",
            }
            for group in GROUPS
        },
    }


def funding(s, rule, bp, filled):
    """Вернуть минимальный внешний взнос после заданных исполнений"""
    try:
        feed.validate(s)
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN "):
            return _unknown(str(exc).split(" ", 1)[1])
        raise

    totals = _claim_totals(s["claims"])
    try:
        feed.require(rule is not None, "нет правила", "UNKNOWN")
        feed.require(rule in feed.RULES, "правило")
        feed.band(bp)
        feed.sells(s, filled)
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN "):
            return _unknown(str(exc).split(" ", 1)[1], s["cash"], totals)
        raise

    marks, cash = s["marks"], s["cash"]
    gross_cents = sum(q * feed.quote(marks[k], bp) for k, q in filled.items())
    marked = sum(q * marks[k] * feed.CENT for k, q in filled.items())
    gross = gross_cents * feed.CENT
    slippage, fee = marked - gross, gross_cents * feed.FEE_BP
    sale_claim = gross - fee
    values = {k: (q - filled.get(k, 0)) * marks[k] * feed.CENT for k, q in s["old"].items()}
    equity, largest = sum(values.values()), max(values.values(), default=0)
    nav = s["nav"] - slippage - fee
    credited_cash = cash + totals["ALL"]
    feed.require(nav == credited_cash + sale_claim + equity, "денежное равенство")

    required_nav = max(1, 10 * largest, (5 * equity + 3) // 4)
    deposit = _deposit(nav, required_nav)
    exit_ok = rule == "caps" or all(value == 0 or k in s["active"] for k, value in values.items())
    return {
        "status": "BREACH" if deposit else "PASS",
        "deposit": deposit,
        "exit_ok": exit_ok,
        "credited_cash": credited_cash,
        "nav": nav,
        "cash": cash,
        "sale_claim": sale_claim,
        "equity": equity,
        "required_nav": required_nav,
        "turnover": marked,
        "slippage": slippage,
        "fee": fee,
        "margin10_x10": nav - 10 * largest,
        "margin80_x10": 8 * nav - 10 * equity,
        "loss": {group: _loss(nav, required_nav, totals[group]) for group in GROUPS},
    }


def _stress_summary(rows, group):
    losses = [(key, row["loss"][group]) for key, row in rows]
    reachable = [(loss["first_loss"], key) for key, loss in losses if loss["first_loss_status"] == "REACHABLE"]
    minimum = min(reachable, default=None)
    maximum = min(((-loss["deposit_at_full_loss"], key) for key, loss in losses), default=None)
    return {
        "initial_breach": sum(loss["first_loss_status"] == "INITIAL_BREACH" for _, loss in losses),
        "reachable": len(reachable),
        "unreachable": sum(loss["first_loss_status"] == "UNREACHABLE" for _, loss in losses),
        "min_positive_first_loss": None if minimum is None else minimum[0],
        "min_positive_key": None if minimum is None else minimum[1],
        "max_deposit_at_full_loss": None if maximum is None else -maximum[0],
        "max_deposit_key": None if maximum is None else maximum[1],
    }


def _mode_summary(cases, mode):
    rows = [(key, result[mode]) for key, result in cases.items() if result[mode]["status"] != "UNKNOWN"]
    return {
        "known": len(rows),
        "cap_breaches": sum(row["status"] == "BREACH" for _, row in rows),
        "exit_failures": sum(not row["exit_ok"] for _, row in rows),
        "max_deposit": max((row["deposit"] for _, row in rows), default=None),
        "loss": {group: _stress_summary(rows, group) for group in GROUPS},
    }


def _scope(cases):
    paired = [r for r in cases.values() if all(r[mode]["status"] != "UNKNOWN" for mode in ("full", "none"))]
    return {
        "scenarios": len(cases),
        "paired": len(paired),
        "lower_deposit_with_full": sum(r["full"]["deposit"] < r["none"]["deposit"] for r in paired),
        "equal_deposit": sum(r["full"]["deposit"] == r["none"]["deposit"] for r in paired),
        "higher_deposit_with_full": sum(r["full"]["deposit"] > r["none"]["deposit"] for r in paired),
        **{mode: _mode_summary(cases, mode) for mode in ("full", "none")},
    }


def study():
    """Сравнить полное исполнение once с отказом в 54 вымышленных случаях"""
    cases, by_bp = {}, {bp: {} for bp in feed.BANDS}
    for key, s, rule, bp in feed.cases():
        feed.require(key not in cases, "повтор случая")
        result = {
            "full": funding(s, rule, bp, feed.once(s, rule)),
            "none": funding(s, rule, bp, {}),
        }
        cases[key] = by_bp[bp][key] = result
    feed.require(len(cases) == 54, "число случаев")
    return {
        "cases": cases,
        "summary": {
            "all": _scope(cases),
            "by_bp": {str(bp): _scope(rows) for bp, rows in by_bp.items()},
        },
    }
