"""Точные границы неблагоприятной цены при сохранении закрепленных исполнений"""

from fractions import Fraction


PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
SCOPES = (*PAIRS, ("B", "H", "M"))
UNITS = ("CENTS_PER_SHARE", "BASIS_POINTS")


def exact(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    return value


def limit_margin(order):
    direction = 1 if order["order"] > 0 else -1
    return direction * (order["limit_cents"] - order["close_cents"])


def conversions(order, unit):
    ticks = limit_margin(order)
    if unit == "CENTS_PER_SHARE":
        return Fraction(ticks)
    return Fraction(ticks * 10_000, order["close_cents"])


def identifying_fields(order):
    return {field: order[field] for field in ("model", "signal", "date", "security_id", "order", "fill",
                                               "close_cents", "limit_cents")}


def slippage_bounds(orders):
    accepted = [row for row in orders if row["fill"]]
    detail = []
    for order in orders:
        ticks = limit_margin(order)
        relative = conversions(order, "BASIS_POINTS")
        executed = bool(order["fill"])
        detail.append({
            **identifying_fields(order), "side": "buy" if order["order"] > 0 else "sell",
            "baseline_status": "FILLED_AT_CLOSE" if executed else "CLOSE_LIMIT_REFUSAL",
            "signed_margin_cents": ticks, "signed_margin_bp": exact(relative),
            "inclusive_limit_cents": ticks if executed else None,
            "inclusive_limit_bp": exact(relative) if executed else None,
            "first_failing_whole_cent": ticks + 1 if executed else None,
            "first_failing_whole_bp": relative.numerator // relative.denominator + 1 if executed else None,
            "one_cent_over_own_limit_bp": exact(Fraction((ticks + 1) * 10_000, order["close_cents"])) if executed else None,
        })
    bounds, witnesses = [], []
    for scope in SCOPES:
        label = "-".join(scope) if len(scope) == 2 else "ALL"
        group = [order for order in accepted if order["model"] in scope]
        for unit in UNITS:
            margins = [(conversions(order, unit), order) for order in group]
            cap = min((value for value, _ in margins), default=None)
            next_step = cap.numerator // cap.denominator + 1 if cap is not None else None
            initial = [(margin, order) for margin, order in margins if margin == cap]
            at_step = [(margin, order) for margin, order in margins if next_step is not None and margin < next_step]
            bounds.append({
                "scope": label, "unit": unit, "status": "OK" if group else "NO_FILL_CONSTRAINT",
                "filled_orders": len(group), "inclusive_upper": exact(cap),
                "continuous_failure_region": "STRICTLY_ABOVE_UPPER" if group else "",
                "first_failing_whole_step": next_step, "boundary_witnesses": len(initial),
                "refusals_at_first_whole_step": len(at_step),
            })
            for kind, selected, shock in (("ACTIVE_AT_INCLUSIVE_BOUNDARY", initial, cap),
                                           ("REFUSED_AT_FIRST_WHOLE_STEP", at_step, next_step)):
                if shock is None:
                    continue
                for value, order in selected:
                    delta = shock if unit == "CENTS_PER_SHARE" else Fraction(order["close_cents"], 10_000) * shock
                    direction = 1 if order["fill"] > 0 else -1
                    witnesses.append({
                        "scope": label, "unit": unit, "case": kind, **identifying_fields(order),
                        "shock": exact(shock), "row_inclusive_margin": exact(value),
                        "stressed_price_cents": exact(Fraction(order["close_cents"]) + direction * delta),
                        "limit_status": "PASS" if value >= shock else "LIMIT_REFUSAL",
                    })
    return {"limit_order_margins.csv": detail, "limit_pair_thresholds.csv": bounds, "limit_witnesses.csv": witnesses}
