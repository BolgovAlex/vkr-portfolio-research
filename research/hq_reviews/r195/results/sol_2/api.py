from collections import defaultdict
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from r195 import feed


VALUE_FIELDS = (
    "nav", "cash", "old_claims", "sale_claim", "held", "equity", "turnover", "slippage",
    "fee", "margin10_x10", "margin80_x10", "exit_ok", "residual", "rows", "slippage_bp",
    "slippage_pct", "slippage_reason", "issue_ok", "total_ok", "admissible",
)


def _sale(name, quantity, mark, left, bp):
    price = feed.quote(mark, bp)
    turnover = quantity * mark * feed.CENT
    gross = quantity * price * feed.CENT
    fee = quantity * price * feed.FEE_BP
    return {
        "name": name,
        "quantity": quantity,
        "mark_cents": mark,
        "price_cents": price,
        "turnover": turnover,
        "gross": gross,
        "fee": fee,
        "slippage": turnover - gross,
        "sale_claim": gross - fee,
        "remaining": left,
    }


def project(s, rule, bp, filled, deposit=0):
    """Проецирует условные продажи и сохраняет исходный счет"""
    try:
        feed.validate(s)
        feed.require(rule is not None, "нет правила", "UNKNOWN")
        feed.require(rule in feed.RULES, "ограничения")
        feed.band(bp)
        feed.require(feed.integer(deposit) % feed.CENT == 0, "шаг взноса")
        feed.sells(s, filled)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return dict.fromkeys(VALUE_FIELDS) | {"status": "UNKNOWN", "reason": reason}
        raise ValueError("STOP") from None

    held = {}
    rows = []
    for name in sorted(s["old"]):
        sold = filled.get(name, 0)
        left = s["old"][name] - sold
        if sold:
            rows.append(_sale(name, sold, s["marks"][name], left, bp))
        if left:
            held[name] = left
    values = [quantity * s["marks"][name] * feed.CENT for name, quantity in held.items()]
    equity = sum(values)
    turnover = sum(row["turnover"] for row in rows)
    slippage = sum(row["slippage"] for row in rows)
    fee = sum(row["fee"] for row in rows)
    sale_claim = sum(row["sale_claim"] for row in rows)

    cash = s["cash"] + deposit
    old_claims = sum(s["claims"].values())
    nav = s["nav"] + deposit - slippage - fee
    residual = nav - (cash + old_claims + sale_claim + equity)
    if residual:
        raise ValueError("STOP")
    margin10 = nav - 10 * max(values, default=0)
    margin80 = 8 * nav - 10 * equity
    issue_ok = nav > 0 and margin10 >= 0
    total_ok = nav > 0 and margin80 >= 0
    exit_ok = rule == "caps" or held.keys() <= set(s["active"])
    return {
        "status": "PASS",
        "nav": nav,
        "cash": cash,
        "old_claims": old_claims,
        "sale_claim": sale_claim,
        "held": held,
        "equity": equity,
        "turnover": turnover,
        "slippage": slippage,
        "fee": fee,
        "margin10_x10": margin10,
        "margin80_x10": margin80,
        "exit_ok": exit_ok,
        "residual": residual,
        "rows": rows,
        "slippage_bp": Fraction(10000 * slippage, turnover) if turnover else None,
        "slippage_pct": Fraction(100 * slippage, turnover) if turnover else None,
        "slippage_reason": None if turnover else "NO_SALES",
        "issue_ok": issue_ok,
        "total_ok": total_ok,
        "admissible": issue_ok and total_ok and exit_ok,
    }


def _counts(results):
    known = [row for row in results if row["status"] == "PASS"]
    return {
        "n": len(results),
        "unknown": len(results) - len(known),
        "admissible": sum(row["admissible"] for row in known),
        "issue_breach": sum(not row["issue_ok"] for row in known),
        "total_breach": sum(not row["total_ok"] for row in known),
        "exit_breach": sum(not row["exit_ok"] for row in known),
        "issue_and_exit_breach": sum(not row["issue_ok"] and not row["exit_ok"] for row in known),
        "nonempty_fills": sum(bool(row["rows"]) for row in known),
    }


def _fill_breakdown(cases):
    return {mode: _counts([case[mode] for case in cases]) for mode in feed.MODES}


def _json_values(value):
    if isinstance(value, Fraction):
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            return format(Decimal(value.numerator) / Decimal(value.denominator), ".18f")
    if isinstance(value, dict):
        return {key: _json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_values(item) for item in value]
    return value


def study():
    cases = {}
    groups = defaultdict(list)
    for key, s, rule, bp in feed.cases():
        full = feed.once(s, rule)
        half = {name: n // 2 for name, n in full.items() if n >= 2}
        case = {
            mode: project(s, rule, bp, filled)
            for mode, filled in (("full", full), ("half", half), ("none", {}))
        }
        cases[key] = case
        groups[f"{rule}/{bp}"].append(case)
    return _json_values({
        "cases": cases,
        "summary": {
            "n_cases": len(cases),
            "all": _fill_breakdown(list(cases.values())),
            "by_rule_and_bp": {key: _fill_breakdown(group) for key, group in groups.items()},
        },
    })
