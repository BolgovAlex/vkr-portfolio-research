"""Точные пороги и исключения подмножеств из одного года"""

from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import combinations
from math import gcd, prod


YEAR_FACTOR = Fraction(201, 200)
CRITERIA = ("SIGN", "STRICT_SIGN", "POS_DELTA", "NEG_DELTA")


def order(value, target=1):
    return "+" if value > target else "-" if value < target else "0"


def log_bp(ratio, count=1):
    with localcontext(prec=75):
        value = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        return value.ln() * 10_000 / count


DELTA_BP = log_bp(YEAR_FACTOR, 12)


def classify(ratio, count):
    """ln(ratio)/count сравнивается с порогами через точные степени"""
    if ratio <= 0 or count < 1:
        raise ValueError("Нужны положительное отношение и непустой набор")
    common = gcd(12, count)
    raised = ratio ** (12 // common)
    barrier = YEAR_FACTOR ** (count // common)
    return dict(SIGN=order(ratio), POS_DELTA=order(raised, barrier), NEG_DELTA=order(raised, 1 / barrier))


def changed(rule, original, new):
    key = "SIGN" if rule == "STRICT_SIGN" else rule
    if rule == "STRICT_SIGN":
        return original[key] != "0" and new[key] != "0" and new[key] != original[key]
    return new[key] != original[key]


def leave_one(ratios, complete):
    initial = classify(complete, len(ratios))
    rows = []
    for value in ratios:
        retained = complete / value
        n = len(ratios) - 1
        relation = classify(retained, n)
        rows.append(dict(retained_ratio_q=retained, remaining_months=n, retained_mean_bp=log_bp(retained, n),
                         retained_sign=relation["SIGN"], retained_vs_pos_delta=relation["POS_DELTA"],
                         retained_vs_neg_delta=relation["NEG_DELTA"],
                         **{f"changes_{rule.lower()}": int(changed(rule, initial, relation)) for rule in CRITERIA}))
    return rows


def exclusion_minima(ratios):
    """Для достижимого изменения перечислить все минимальные наборы"""
    if len(ratios) != 12:
        raise ValueError("Нужны все 12 месяцев одного года")
    full = prod(ratios)
    initial = classify(full, 12)
    low, high = min(ratios), max(ratios)
    extremes = classify(low, 1), classify(high, 1)
    open_rules = tuple(rule for rule in CRITERIA if any(changed(rule, initial, end) for end in extremes))
    found = {}
    witness_rows = []
    for k in range(1, 12):
        if not open_rules:
            break
        matching = {rule: [] for rule in open_rules}
        for omitted in combinations(range(12), k):
            remaining = 12 - k
            ratio = full / prod(ratios[i] for i in omitted)
            relation = classify(ratio, remaining)
            for rule in open_rules:
                if changed(rule, initial, relation):
                    matching[rule].append((omitted, ratio, relation))
        reached = {rule for rule, rows in matching.items() if rows}
        for rule in open_rules:
            if rule not in reached:
                continue
            candidates = matching[rule]
            common_months = set(candidates[0][0]).intersection(*(set(item[0]) for item in candidates[1:]))
            found[rule] = dict(min_excluded=k, witness_count=len(candidates),
                               mandatory_months=month_text(sorted(common_months)))
            for omitted, ratio, relation in candidates:
                witness_rows.append(dict(criterion=rule, excluded_months=month_text(omitted),
                                         excluded_count=k, remaining_count=12 - k,
                                         retained_ratio_q=ratio, retained_mean_bp=log_bp(ratio, 12 - k),
                                         retained_sign=relation["SIGN"],
                                         retained_vs_pos_delta=relation["POS_DELTA"],
                                         retained_vs_neg_delta=relation["NEG_DELTA"]))
        open_rules = tuple(rule for rule in open_rules if rule not in reached)
    if open_rules:
        raise AssertionError("Одиночный экстремальный месяц должен быть достижим")
    summary = []
    for rule in CRITERIA:
        key = "SIGN" if rule == "STRICT_SIGN" else rule
        hit = found.get(rule)
        extremes_payload = dict(min_single_ratio_q=low, max_single_ratio_q=high,
                                min_single_mean_bp=log_bp(low), max_single_mean_bp=log_bp(high),
                                min_single_comparator=extremes[0][key], max_single_comparator=extremes[1][key])
        zero = rule == "STRICT_SIGN" and initial["SIGN"] == "0"
        summary.append(dict(criterion=rule, baseline=initial[key],
                            status="OK" if hit else "NOT_APPLICABLE" if zero else "IMPOSSIBLE",
                            reason="" if hit else "BASELINE_ZERO" if zero else "SINGLE_MONTH_EXTREMA",
                            **(hit or dict(min_excluded=None, witness_count=0, mandatory_months="")),
                            **extremes_payload))
    return summary, witness_rows


def month_text(indexes):
    return "|".join(f"{i + 1:02d}" for i in indexes)
