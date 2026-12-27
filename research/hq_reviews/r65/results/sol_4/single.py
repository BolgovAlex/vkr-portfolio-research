"""Точные пороги одноточечного стресса и сравнение с единым сдвигом"""

from fractions import Fraction


PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
MODELS = ("B", "H", "M")


def exact(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    return value


def exact_rows(rows):
    return [{field: exact(value) for field, value in row.items()} for row in rows]


def individual_caps(groups, checks):
    caps = {}
    detail = []
    for key, group in sorted(groups.items()):
        bounds = {row["id"]: Fraction(row["slack_micro"]) / row["rates"][key]
                  for row in checks if row["rates"].get(key, 0) > 0}
        cash_cap = min(bounds.values(), default=None)
        price_cap = Fraction(group["limit_bps"])
        limit = min(price_cap, cash_cap) if cash_cap is not None else price_cap
        caps[key] = limit
        detail.append({
            "key": key, "price_cap_bp": price_cap, "cash_cap_bp": cash_cap, "effective_cap_bp": limit,
            "price_binds": limit == price_cap,
            "cash_checks_at_cap": " ".join(check for check, value in sorted(bounds.items()) if value == limit),
            "first_integer_over_cap_bp": limit.numerator // limit.denominator + 1,
            **{f"loss_{model}_micro_per_bp": group["cost_by_model"].get(model, 0) for model in MODELS},
        })
    return caps, detail


def cash_witness(scenario, pair, shifts, checks):
    rows = []
    for check in checks:
        cost = sum(check["rates"].get(key, 0) * shift for key, shift in shifts.items())
        slack = check["slack_micro"] - cost
        rows.append({
            "scenario": scenario, "pair": pair, "check": check["id"], "model": check["model"],
            "signal": check["signal"], "date": check["date"], "phase": check["phase"],
            "initial_slack_micro": check["slack_micro"], "loss_micro": cost,
            "remaining_slack_micro": slack, "status": "OK" if slack >= 0 else "STOP",
        })
    return rows


def price_witness(scenario, pair, shifts, groups):
    for key, shift in shifts.items():
        group = groups[key]
        for order in group["orders"]:
            direction = 1 if order["fill"] > 0 else -1
            base = order["close_cents"]
            delta = Fraction(base, 10_000) * shift
            price = base + direction * delta
            limit = order["limit_cents"]
            yield {
                "scenario": scenario, "pair": pair, "key": key, "model": order["model"],
                "fill_shares": order["fill"], "shock_bp": shift, "adverse_price_move_cents": delta,
                "close_cents": base, "stressed_price_cents": price, "limit_cents": limit,
                "status": "OK" if direction * (price - limit) <= 0 else "STOP",
            }


def single_pair(groups, caps, left, right, gap):
    sign = (gap > 0) - (gap < 0)
    target = abs(gap)
    pair = f"{left}-{right}"
    records = []
    for key, group in sorted(groups.items()):
        rate = sign * (group["cost_by_model"].get(left, 0) - group["cost_by_model"].get(right, 0))
        cap = caps[key]
        touch = Fraction(target) / rate if rate > 0 else None
        first = touch.numerator // touch.denominator + 1 if touch is not None else None
        touch_allowed = touch is not None and touch <= cap
        cross_allowed = touch is not None and touch < cap
        records.append({
            "pair": pair, "key": key, "signed_gap_micro": gap, "directional_reduction_micro_per_bp": rate,
            "effective_cap_bp": cap, "max_reduction_micro": max(rate, 0) * cap,
            "unconstrained_touch_bp": touch, "touch_allowed": touch_allowed, "cross_allowed": cross_allowed,
            "first_integer_cross_bp": first if first is not None and first <= cap else None,
        })
    best = max(records, key=lambda row: row["max_reduction_micro"], default=None)
    touch = min((row for row in records if row["touch_allowed"]),
                key=lambda row: (row["unconstrained_touch_bp"], row["key"]), default=None)
    cross = min((row for row in records if row["cross_allowed"]),
                key=lambda row: (row["unconstrained_touch_bp"], row["key"]), default=None)
    integer = min((row for row in records if row["first_integer_cross_bp"] is not None),
                  key=lambda row: (row["first_integer_cross_bp"], row["key"]), default=None)
    summary = {
        "pair": pair, "initial_gap_micro": gap,
        "single_status": "CROSS" if cross else ("TOUCH" if touch or not gap else "NO"),
        "single_touch_bp": touch["unconstrained_touch_bp"] if touch else (0 if not gap else None),
        "single_touch_key": touch["key"] if touch else None,
        "single_cross_infimum_bp": cross["unconstrained_touch_bp"] if cross else None,
        "single_first_whole_cross_bp": integer["first_integer_cross_bp"] if integer else None,
        "single_first_whole_cross_key": integer["key"] if integer else None,
        "max_single_reduction_micro": best["max_reduction_micro"] if best else 0,
        "max_single_reduction_key": best["key"] if best else None,
    }
    scenarios = []
    if touch is not None:
        edge_bp = touch["unconstrained_touch_bp"]
        scenarios.append(("SINGLE_EQUALITY", touch, edge_bp))
        price = groups[touch["key"]]["close_cents"]
        edge_cents = edge_bp * Fraction(price, 10_000)
        whole_below = edge_cents.numerator // edge_cents.denominator
        for label, cents in (("SINGLE_CENT_AT_OR_BELOW", whole_below),
                             ("SINGLE_CENT_FIRST_ABOVE", whole_below + 1)):
            tick_bp = Fraction(cents * 10_000, price)
            if tick_bp <= touch["effective_cap_bp"]:
                scenarios.append((label, touch, tick_bp))
    if cross is not None and integer is None:
        interior = (cross["effective_cap_bp"] + cross["unconstrained_touch_bp"]) / 2
        scenarios.append(("SINGLE_STRICT_CONTINUOUS", cross, interior))
    if integer is not None:
        scenarios.append(("SINGLE_FIRST_WHOLE_CROSS", integer, integer["first_integer_cross_bp"]))
    return summary, records, scenarios


def single_stress(groups, checks, nav):
    caps, limits = individual_caps(groups, checks)
    summary, by_key, witnesses, cash, prices = [], [], [], [], []
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        gap = nav[left] - nav[right]
        result, keys, scenarios = single_pair(groups, caps, left, right, gap)
        summary.append(result)
        by_key.extend(keys)
        for scenario, row, shock in scenarios:
            shifts = {row["key"]: shock}
            price_rows = list(price_witness(scenario, pair, shifts, groups))
            cash_rows = cash_witness(scenario, pair, shifts, checks)
            used = [*price_rows, *cash_rows]
            if any(x["status"] != "OK" for x in used):
                raise ValueError(f"{pair}/{scenario}/WITNESS_REJECTED")
            costs = groups[row["key"]]["cost_by_model"]
            witnesses.append({
                "pair": pair, "scenario": scenario, "key": row["key"], "shock_bp": shock,
                "conditional_gap_micro": gap - shock * (costs.get(left, 0) - costs.get(right, 0)),
                "adverse_price_move_cents": Fraction(groups[row["key"]]["close_cents"], 10_000) * shock,
                "minimum_cash_slack_micro": min((x["remaining_slack_micro"] for x in cash_rows), default=None),
                "checked_cash_rows": len(cash_rows), "checked_price_rows": len(price_rows),
            })
            cash.extend(cash_rows)
            prices.extend(price_rows)
    tables = {"key_caps.csv": limits, "single_by_key.csv": by_key, "single_thresholds.csv": summary,
              "single_witnesses.csv": witnesses, "single_witness_cash.csv": cash, "single_witness_prices.csv": prices}
    return {"summary": {row["pair"]: exact_rows([row])[0] for row in summary},
            "rows": {name: exact_rows(rows) for name, rows in tables.items()}}


def uniform_stress(groups, checks, nav):
    ceilings = [(Fraction(group["limit_bps"]), key) for key, group in groups.items()]
    ceilings.extend((Fraction(row["slack_micro"]) / sum(row["rates"].values()), row["id"])
                    for row in checks if sum(row["rates"].values()) > 0)
    cap, key = min(ceilings, default=(Fraction(0), "NO_FILLED_ORDERS"))
    total = {model: sum(group["cost_by_model"].get(model, 0) for group in groups.values()) for model in MODELS}
    whole = cap.numerator // cap.denominator
    pairs = []
    for left, right in PAIRS:
        base = nav[left] - nav[right]
        charge = total[left] - total[right]
        orient = (base > 0) - (base < 0)
        overlap_micro = 0
        directional_rates = []
        for group in groups.values():
            positions = {row["model"]: abs(row["fill"]) for row in group["orders"]}
            overlap_micro += min(positions.get(left, 0), positions.get(right, 0)) * group["close_cents"] * 10_000
            directional_rates.append(orient * (group["cost_by_model"].get(left, 0) - group["cost_by_model"].get(right, 0)))
        pairs.append({
            "pair": f"{left}-{right}", "initial_gap_micro": base, "gap_at_uniform_cap_micro": base - cap * charge,
            "gap_at_last_integer_uniform_micro": base - whole * charge,
            "left_loss_micro_per_bp": total[left], "right_loss_micro_per_bp": total[right],
            "uniform_net_loss_micro_per_bp": charge, "same_side_shared_turnover_micro": overlap_micro,
            "beneficial_key_sensitivity_micro_per_bp": sum(max(0, rate) for rate in directional_rates),
            "opposing_key_sensitivity_micro_per_bp": sum(max(0, -rate) for rate in directional_rates),
        })
    per_model = [{
        "model": model,
        "turnover_micro": sum(abs(order["fill"]) * order["close_cents"] * 10_000
                              for group in groups.values() for order in group["orders"] if order["model"] == model),
        "exposure_micro_per_bp": total[model],
        "loss_at_last_integer_micro": total[model] * whole,
    } for model in MODELS]
    witness = [
        row for step in (whole, whole + 1)
        for row in cash_witness(f"UNIFORM_{step}_BP", "ALL", dict.fromkeys(groups, step), checks)
    ]
    return {
        "summary": {
            "cap_bp": exact(cap), "binding_key": key, "last_feasible_whole_bp": whole,
            "first_failing_whole_bp": whole + 1,
            "pairs": {row["pair"]: exact_rows([row])[0] for row in pairs},
        },
        "rows": {"uniform_pair_comparison.csv": exact_rows(pairs), "uniform_turnover.csv": exact_rows(per_model),
                 "uniform_cash_checks.csv": exact_rows(witness)},
    }
