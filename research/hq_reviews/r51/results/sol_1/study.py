"""Применение неравенств и разложение эффекта активных бумаг"""

from fractions import Fraction

from .exposure import action_rows, exposure_rows
from .inputs import DATES, LAST, MODELS, PAIRS, SCOPE
from .limits import ONE, ZERO, ordered_effect, rules, solve, strictly_positive


def scale_row(domain, model, date, interval, by_key):
    who, x = None, None
    if interval.impossible:
        who, x = by_key[interval.impossible[0]], ZERO
    elif not interval.feasible:
        if interval.low > ONE:
            who, x = by_key[interval.lower[0]], ONE
        else:
            who, x = by_key[interval.upper[0]], interval.low
    deficit = who.intercept + who.slope * x if who is not None and x is not None else None
    return dict(
        scope=SCOPE, domain=domain, model=model, date=date, interval=interval.label,
        lower=interval.low, upper=interval.high, lower_constraints=" ".join(interval.lower),
        upper_constraints=" ".join(interval.upper), impossible_constraints=" ".join(interval.impossible),
        reason=interval.reason, witness_x=x, witness_constraint=who.key if who is not None else None,
        witness_lhs_micro=deficit,
    )


def effect_row(domain, model, pair, slope, relative, interval, date=None):
    low, high, xmin, xmax = ordered_effect(slope, interval)
    relative_low, relative_high, _, _ = ordered_effect(relative, interval)
    return dict(
        scope=SCOPE, domain=domain, model=model, pair=pair, date=date, interval=interval.label,
        unconstrained_gain_at_one_micro=slope, reason=interval.reason, gain_low_micro=low,
        gain_high_micro=high, x_at_gain_low=xmin, x_at_gain_high=xmax,
        gain_low_relative=relative_low, gain_high_relative=relative_high,
        strictly_positive_usd=strictly_positive(slope, interval),
        strictly_negative_usd=strictly_positive(-slope, interval),
    )


def calculate(positions, levels, rights):
    exposure, states = exposure_rows(positions, levels, rights)
    actions, totals = action_rows(positions, rights, states)
    dated = {
        (model, day): tuple(rules(model, day, positions[model], states[model, day, "EXIT"], states[model, day, "FULL"]))
        for model in MODELS for day in DATES
    }
    per_model = {model: tuple(rule for day in DATES for rule in dated[model, day]) for model in MODELS}
    constraints = tuple(rule for model in MODELS for rule in per_model[model])
    by_key = {rule.key: rule for rule in constraints}
    day_intervals = {key: solve(value) for key, value in dated.items()}
    model_intervals = {model: solve(per_model[model]) for model in MODELS}
    common = solve(constraints)
    scales = [scale_row("SINGLE_DAY", model, day, interval, by_key)
              for (model, day), interval in day_intervals.items()]
    scales.extend(scale_row("BOTH_DAYS", model, None, model_intervals[model], by_key) for model in MODELS)
    scales.append(scale_row("ALL_BOOKS_BOTH_DAYS", None, None, common, by_key))
    inequalities = [dict(
        scope=SCOPE, model=rule.model, date=rule.day, constraint_id=rule.key, limit=rule.rule,
        security_id=rule.security_id, symbol=rule.symbol, intercept_micro=rule.intercept, slope_micro=rule.slope,
    ) for rule in constraints]
    exits = {model: states[model, LAST, "EXIT"].nav for model in MODELS}
    slopes = {model: states[model, LAST, "FULL"].nav - exits[model] for model in MODELS}
    relative_slopes = {model: Fraction(slopes[model], exits[model]) for model in MODELS}
    effects = []
    for model in MODELS:
        for day in DATES:
            effects.append(effect_row("MODEL_SINGLE_DAY", model, None, slopes[model], relative_slopes[model],
                                      day_intervals[model, day], date=day))
        for domain, interval in (("MODEL_BOTH_DAYS", model_intervals[model]), ("ALL_BOOKS_BOTH_DAYS", common)):
            effects.append(effect_row(domain, model, None, slopes[model], relative_slopes[model], interval))
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        slope = slopes[left] - slopes[right]
        relative = relative_slopes[left] - relative_slopes[right]
        for day in DATES:
            same_day = solve(dated[left, day] + dated[right, day])
            effects.append(effect_row("PAIR_SINGLE_DAY", None, pair, slope, relative, same_day, date=day))
        joint = solve(per_model[left] + per_model[right])
        for domain, interval in (("PAIR_BOTH_DAYS", joint), ("ALL_BOOKS_BOTH_DAYS", common)):
            effects.append(effect_row(domain, None, pair, slope, relative, interval))
    return {
        "exposure.csv": exposure, "actions.csv": actions, "action_totals.csv": totals,
        "inequalities.csv": inequalities, "scale.csv": scales, "effects.csv": effects,
    }
