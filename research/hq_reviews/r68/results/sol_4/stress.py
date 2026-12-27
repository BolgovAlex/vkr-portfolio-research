"""Статическая чувствительность фиксированных исполнений без пересчета счета"""

from fractions import Fraction


MODELS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
FEE_BP = 3
BP_SCALE = 10_000
MICRO_PER_CENT = 10_000
MICRO_PER_USD = 1_000_000
MAX_BP = 100


def execution_groups(orders):
    """Группирует исполненные строки по общему сдвигу цены"""
    groups = {}
    for order in orders:
        fill = order["filled"]
        if not fill:
            continue
        execution = order["execution"]
        security = order["security_id"]
        model = order["model"]
        side = "buy" if fill > 0 else "sell"
        direction = 1 if fill > 0 else -1
        close = order["close_cents"]
        headroom = Fraction(direction * (order["limit_cents"] - close) * BP_SCALE, close)
        key = f"{execution}/{security}/{side}"
        if key not in groups:
            groups[key] = {
                "date": execution,
                "side": side,
                "close_cents": close,
                "cap_bp": headroom,
                "price_micro_per_bp": dict.fromkeys(MODELS, 0),
                "fee_micro_per_bp": dict.fromkeys(MODELS, 0),
                "slopes_micro": dict.fromkeys(MODELS, 0),
                "orders": [],
            }
        group = groups[key]
        group["cap_bp"] = min(group["cap_bp"], headroom)
        price_loss = abs(fill) * close * Fraction(MICRO_PER_CENT, BP_SCALE)
        fee_delta = price_loss * Fraction(direction * FEE_BP, BP_SCALE)
        group["price_micro_per_bp"][model] += price_loss
        group["fee_micro_per_bp"][model] += fee_delta
        group["slopes_micro"][model] += price_loss + fee_delta
        group["orders"].append(order)
    return dict(sorted(groups.items()))


def total_rates(groups):
    return {
        model: {
            "price": sum(group["price_micro_per_bp"][model] for group in groups.values()),
            "fee": sum(group["fee_micro_per_bp"][model] for group in groups.values()),
        }
        for model in MODELS
    }


def cost_row(price, fee, initial):
    total = price + fee
    return {
        "price_cost_micro": price,
        "fee_delta_micro": fee,
        "net_cost_micro": total,
        "price_cost_usd": Fraction(price, MICRO_PER_USD),
        "fee_delta_usd": Fraction(fee, MICRO_PER_USD),
        "net_cost_usd": Fraction(total, MICRO_PER_USD),
        "price_cost_pct_initial": Fraction(price * 100, initial),
        "fee_delta_pct_initial": Fraction(fee * 100, initial),
        "net_cost_pct_initial": Fraction(total * 100, initial),
    }


def uniform_results(groups, initial_nav, end_nav, radii):
    """Один неблагоприятный сдвиг для всех цен и счетов"""
    common_cap = min((group["cap_bp"] for group in groups.values()), default=None)
    rates = total_rates(groups)
    costs = []
    gaps = []
    coefficients = []
    rate_differences = {}
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        difference = sum(rates[left].values()) - sum(rates[right].values())
        rate_differences[pair] = difference
        coefficients.append({
            "pair": pair,
            "initial_gap_micro": end_nav[left] - end_nav[right],
            "gap_loss_micro_per_bp": difference,
            "uniform_limit_bp": common_cap,
        })

    for radius in radii:
        admissible = common_cap is None or radius <= common_cap
        price_status = "PRICE_ELIGIBLE" if admissible else "LIMIT_FAIL"
        net = {}
        for model in MODELS:
            cost = cost_row(
                rates[model]["price"] * radius, rates[model]["fee"] * radius, initial_nav[model]
            )
            costs.append({
                "shift_bp": radius,
                "model": model,
                "price_status": price_status,
                **cost,
            })
            net[model] = cost["net_cost_micro"]
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            base_gap = end_nav[left] - end_nav[right]
            algebra_gap = base_gap - net[left] + net[right]
            if algebra_gap != base_gap - radius * rate_differences[pair]:
                raise ArithmeticError(f"Сдвиг и изменение разности не согласованы {pair}")
            gaps.append({
                "shift_bp": radius,
                "shift_pct": Fraction(radius, 100),
                "pair": pair,
                "price_status": price_status,
                "fixed_gap_micro": algebra_gap if admissible else None,
                "fixed_gap_status": "CONDITIONAL" if admissible else "UNKNOWN",
                "algebra_gap_micro": algebra_gap,
                "cash_status": "UNKNOWN",
                "execution_status": "UNKNOWN",
            })
    return {
        "uniform_coefficients.csv": coefficients,
        "uniform_costs.csv": costs,
        "uniform_gaps.csv": gaps,
    }


def keywise_results(groups, initial_nav, end_nav, radii):
    """Точные границы после поключевого ограничения общей верхней границы"""
    bounds = []
    costs = []
    for radius in radii:
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            base_gap = end_nav[left] - end_nav[right]
            cell = {
                "radius_bp": radius,
                "radius_pct": Fraction(radius, 100),
                "pair": pair,
                "cash_status": "UNKNOWN",
                "execution_status": "UNKNOWN",
            }
            for bound, direction in (("min", 1), ("max", -1)):
                components = {model: [0, 0] for model in (left, right)}
                for group in groups.values():
                    differential = group["slopes_micro"][left] - group["slopes_micro"][right]
                    if differential * direction <= 0:
                        continue
                    shift = min(radius, group["cap_bp"])
                    for model, values in components.items():
                        values[0] += shift * group["price_micro_per_bp"][model]
                        values[1] += shift * group["fee_micro_per_bp"][model]
                gap = base_gap - sum(components[left]) + sum(components[right])
                cell[f"{bound}_gap_micro"] = gap
                cell[f"{bound}_gap_usd"] = Fraction(gap, MICRO_PER_USD)
                for model, (price, fee) in components.items():
                    costs.append({
                        "radius_bp": radius,
                        "pair": pair,
                        "bound": bound,
                        "model": model,
                        **cost_row(price, fee, initial_nav[model]),
                    })
            bounds.append(cell)
    return {"keywise_bounds.csv": bounds, "keywise_costs.csv": costs}


def key_rate_rows(groups):
    rows = []
    for key, group in groups.items():
        _, security, _ = key.split("/")
        for model in MODELS:
            if not group["slopes_micro"][model]:
                continue
            rows.append({
                "key": key,
                "execution": group["date"],
                "security_id": security,
                "side": group["side"],
                "close_cents": group["close_cents"],
                "cap_bp": group["cap_bp"],
                "model": model,
                "price_micro_per_bp": group["price_micro_per_bp"][model],
                "fee_micro_per_bp": group["fee_micro_per_bp"][model],
                "net_micro_per_bp": group["slopes_micro"][model],
            })
    return rows
