"""Единая уступка к условным ценам при фиксированных лотах R55."""

from fractions import Fraction


MODELS = ("H", "B", "M")
SCOPE = "PREFIX_R25_R33"
FEE_BP = 3
REFERENCE_FEE_BP = 10


def analyze_steps(trades):
    terms = {model: [] for model in MODELS}
    targets = dict.fromkeys(MODELS, 0)
    for row in trades:
        model = row["model"]
        signed_qty = row["signed_qty"]
        direction = 1 if signed_qty > 0 else -1
        qty = abs(signed_qty)
        price = row["price_cents"]
        cap = direction * (row["limit_cents"] - price)
        if cap < 0 or not qty or price <= 0:
            raise ValueError(f"Некорректная условная сделка: {row}")
        terms[model].append((cap, qty * (10_000 + direction * FEE_BP)))
        targets[model] += qty * price * (REFERENCE_FEE_BP - FEE_BP)

    # При общей уступке выше максимального запаса все суммы уже постоянны
    saturation = max((cap for book in terms.values() for cap, _ in book), default=0)
    curves = {
        model: tuple(
            sum(slope * min(step, cap) for cap, slope in book)
            for step in range(saturation + 1)
        )
        for model, book in terms.items()
    }
    thresholds = []
    crossings = {}
    for model in MODELS:
        target = targets[model]
        curve = curves[model]
        first = next((step for step, value in enumerate(curve) if value >= target), None)
        crossings[model] = first
        if first is None:
            last_below = saturation
            exact = None
        elif first == 0:
            last_below = None
            exact = Fraction(0)
        else:
            # Между соседними целыми шагами все слагаемые аффинны
            last_below = first - 1
            increase = curve[first] - curve[last_below]
            exact = last_below + Fraction(target - curve[last_below], increase)
        thresholds.append({
            "scope": SCOPE,
            "model": model,
            "fee_bp": FEE_BP,
            "reference_fee_bp": REFERENCE_FEE_BP,
            "target_micro": target,
            "last_below_cents": last_below,
            "last_below_extra_micro": curve[last_below] if last_below is not None else None,
            "first_reaching_cents": first,
            "first_reaching_extra_micro": curve[first] if first is not None else None,
            "first_reaching_delta_micro": curve[first] - target if first is not None else None,
            "continuous_threshold_cents": exact,
            "saturation_cents": saturation,
            "saturation_extra_micro": curve[-1],
            "threshold_status": "REACHED" if first is not None else "UNREACHABLE",
        })

    low, witnesses = minimax_witnesses(curves, targets, saturation)
    tables = {
        "quote_steps.csv": thresholds,
        "quote_minimax.csv": witnesses,
    }
    return tables, curves, targets, low, crossings


def minimax_witnesses(curves, targets, saturation):
    deviations = [
        tuple(curves[model][step] - targets[model] for model in MODELS)
        for step in range(saturation + 1)
    ]
    errors = [max(map(abs, values)) for values in deviations]
    optimum = min(errors)
    minimizing = [step for step, error in enumerate(errors) if error == optimum]

    # Максимальная недоплата убывает, максимальная переплата растет
    # Поэтому все минимумы на сетке образуют один отрезок
    low, high = minimizing[0], minimizing[-1]
    report_steps = {low, high}
    if low > 0:
        report_steps.add(low - 1)
    if high < saturation:
        report_steps.add(high + 1)

    witnesses = []
    for step in sorted(report_steps):
        values = deviations[step]
        for model, delta in zip(MODELS, values, strict=True):
            witnesses.append({
                "scope": SCOPE,
                "model": model,
                "fee_bp": FEE_BP,
                "reference_fee_bp": REFERENCE_FEE_BP,
                "step_cents": step,
                "target_micro": targets[model],
                "extra_micro": curves[model][step],
                "delta_micro": delta,
                "max_shortfall_micro": max(0, -min(values)),
                "max_overage_micro": max(0, max(values)),
                "max_abs_error_micro": errors[step],
                "is_minimizer": int(errors[step] == optimum),
                "minimizer_low_cents": low,
                "minimizer_high_checked_cents": high,
                "minimizer_tail": int(high == saturation),
                "candidates_checked": saturation + 1,
                "common_exact_match": int(optimum == 0),
            })
    return low, witnesses
