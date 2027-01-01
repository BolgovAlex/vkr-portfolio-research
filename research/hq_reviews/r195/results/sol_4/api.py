"""Запас стоимостных лимитов при независимой переоценке учебного остатка"""

from collections import Counter
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from r195 import feed


def _jsonable(value):
    if isinstance(value, Fraction):
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
            d = Decimal(value.numerator) / Decimal(value.denominator)
        return format(d, "f") if d.as_tuple().exponent <= -12 else f"{d:.12f}"
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def _price_rates(slippage, fee, turnover, gross):
    price_fraction = Fraction(slippage, turnover) if turnover else None
    return {
        "slippage_bp": None if price_fraction is None else 10_000 * price_fraction,
        "slippage_pct": None if price_fraction is None else 100 * price_fraction,
        "fee_bp_of_execution": Fraction(10_000 * fee, gross) if gross else None,
        "fee_bp_of_marks": Fraction(10_000 * fee, turnover) if turnover else None,
        "fee_pct_of_marks": Fraction(100 * fee, turnover) if turnover else None,
        "rates_reason": None if turnover else "NO_TURNOVER",
    }


def _sales(s, bp, filled):
    rows = {}
    for key, qty in sorted(filled.items()):
        mark = s["marks"][key]
        price = feed.quote(mark, bp)
        turnover = qty * mark * feed.CENT
        gross = qty * price * feed.CENT
        slippage = turnover - gross
        fee = qty * price * feed.FEE_BP
        rows[key] = {
            "quantity": qty,
            "mark_cents": mark,
            "price_cents": price,
            "concession_cents": mark - price,
            "one_tick_bp": Fraction(10_000, mark),
            "turnover": turnover,
            "gross": gross,
            "slippage": slippage,
            "fee": fee,
            **_price_rates(slippage, fee, turnover, gross),
        }
    totals = {k: sum(row[k] for row in rows.values()) for k in ("turnover", "gross", "slippage", "fee")}
    return rows, totals


def _limits(values, nav):
    equity = sum(values.values())
    lines = {k: {"margin_x10": nav - 10 * v, "slope_x10": equity + 8 * v} for k, v in values.items()}
    lines["TOTAL"] = {"margin_x10": 8 * nav - 10 * equity, "slope_x10": 2 * equity}
    return lines


def _witnesses(binding, held):
    result = {}
    for key in binding:
        if key == "DOMAIN":
            result[key] = {"up": [], "down": list(held), "reason": "UPPER_DOMAIN"}
        elif key == "TOTAL":
            result[key] = {"up": list(held), "down": [], "margin_x10": 0}
        else:
            result[key] = {"up": [key], "down": [k for k in held if k != key], "margin_x10": 0}
    return result


def _cushion(s, rule, bp, filled, deposit):
    feed.validate(s)
    feed.require(rule is not None, "нет условий", "UNKNOWN")
    feed.require(rule in feed.RULES, "ограничения")
    feed.band(bp)
    feed.sells(s, filled)
    feed.require(feed.integer(deposit) % feed.CENT == 0, "шаг пополнения")

    sales, amounts = _sales(s, bp, filled)
    turnover, gross, slippage, fee = (amounts[key] for key in ("turnover", "gross", "slippage", "fee"))
    held = {
        k: qty - filled.get(k, 0) for k, qty in sorted(s["old"].items()) if qty > filled.get(k, 0)
    }
    values = {k: qty * s["marks"][k] * feed.CENT for k, qty in held.items()}
    cash, old_claims, sale_claim = s["cash"] + deposit, sum(s["claims"].values()), gross - fee
    cash_and_claims = cash + old_claims + sale_claim
    nav = s["nav"] + deposit - slippage - fee
    equity = sum(values.values())
    if nav <= 0 or nav != cash_and_claims + equity:
        raise ValueError("STOP")

    constraints = _limits(values, nav)
    breaches = [key for key, line in constraints.items() if line["margin_x10"] < 0]
    radius, binding = None, []
    if not breaches:
        candidates = {
            key: Fraction(line["margin_x10"], line["slope_x10"])
            for key, line in constraints.items() if line["slope_x10"]
        }
        candidates["DOMAIN"] = Fraction(1)
        radius = min(candidates.values())
        binding = [key for key, candidate in candidates.items() if candidate == radius]

    return {
        "status": "BREACH" if breaches else "PASS",
        "exit_ok": rule == "caps" or held.keys() <= set(s["active"]),
        "nav": nav,
        "cash": cash,
        "old_claims": old_claims,
        "sale_claim": sale_claim,
        "fixed_cash_and_claims": cash_and_claims,
        "held": held,
        "held_value": values,
        "equity": equity,
        **amounts,
        **_price_rates(slippage, fee, turnover, gross),
        "sales": sales,
        "margin10_x10": nav - 10 * max(values.values(), default=0),
        "margin80_x10": constraints["TOTAL"]["margin_x10"],
        "constraints": constraints,
        "breaches": breaches,
        "radius": radius,
        "radius_pct": None if radius is None else 100 * radius,
        "radius_bp": None if radius is None else 10_000 * radius,
        "radius_exact": None if radius is None else {"numerator": radius.numerator, "denominator": radius.denominator},
        "attained": None if radius is None else True,
        "radius_reason": "INITIAL_BREACH" if breaches else None,
        "binding": binding,
        "witnesses": _witnesses(binding, held),
    }


def cushion(s, rule, bp, filled, deposit=0):
    """Проверить остаток после указанных исполнений и вернуть точный порог"""
    try:
        return _jsonable(_cushion(s, rule, bp, filled, deposit))
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN"):
            return {"status": "UNKNOWN", "reason": "MISSING_INPUT", "exit_ok": None,
                    "slippage_bp": None, "radius": None, "binding": []}
        raise ValueError("STOP") from None


def _range(reports, key):
    valid = [(case, report[key]) for case, report in reports.items() if report[key] is not None]
    if not valid:
        return {"low": None, "high": None, "low_case": None, "high_case": None}
    lo, low = min(valid, key=lambda a: a[1])
    hi, high = max(valid, key=lambda a: a[1])
    return {"low": low, "high": high, "low_case": lo, "high_case": hi}


def _summarize(reports):
    bindings = Counter(k for report in reports.values() for k in report["binding"])
    statuses = Counter(report["status"] for report in reports.values())
    trades = [r for report in reports.values() for r in report["sales"].values()]
    return {
        "cases": len(reports),
        "pass": statuses["PASS"],
        "breach": statuses["BREACH"],
        "issue_breach": sum(r["margin10_x10"] < 0 for r in reports.values()),
        "total_breach": sum(r["margin80_x10"] < 0 for r in reports.values()),
        "exit_ok": sum(r["exit_ok"] for r in reports.values()),
        "with_sales": sum(bool(r["turnover"]) for r in reports.values()),
        "with_sales_no_price_concession": sum(bool(r["turnover"]) and not r["slippage"] for r in reports.values()),
        "sale_lines": len(trades),
        "sale_lines_without_price_concession": sum(not r["slippage"] for r in trades),
        "slippage_bp": _range(reports, "slippage_bp"),
        "slippage_pct": _range(reports, "slippage_pct"),
        "fee_bp_of_marks": _range(reports, "fee_bp_of_marks"),
        "radius_pct": _range(reports, "radius_pct"),
        "radius_bp": _range(reports, "radius_bp"),
        "bindings": dict(sorted(bindings.items())),
    }


def study():
    """Проверить once во всех случаях, отдельно сохранить контроль без исполнения"""
    cases = {}
    bands = {(rule, bp): {} for rule in feed.RULES for bp in sorted(feed.BANDS)}
    none = {rule: {} for rule in feed.RULES}
    for key, s, rule, bp in feed.cases():
        if key in cases:
            raise ValueError("STOP")
        report = _cushion(s, rule, bp, feed.once(s, rule), 0)
        cases[key] = report
        bands[rule, bp][key] = report
        if bp == 10:
            none[rule][key] = _cushion(s, rule, bp, {}, 0)
    if len(cases) != 54 or any(len(group) != 9 for group in bands.values()):
        raise ValueError("STOP")
    return _jsonable({
        "cases": cases,
        "summary": {
            "band_comparison": [
                {"rule": rule, "requested_bp": bp, **_summarize(reports)}
                for (rule, bp), reports in bands.items()
            ],
            "no_fill_control": {
                rule: {
                    **_summarize(reports),
                    "breach_cases": [key for key, row in reports.items() if row["breaches"]],
                }
                for rule, reports in none.items()
            },
        },
    })
