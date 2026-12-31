"""Раздельные наблюдения, потолок источников и проверка медианы"""

from collections import Counter
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
from statistics import median

PRIORITY = ("snapshot", "s02", "s03")
PAIRS = tuple(combinations(PRIORITY, 2))
MIN_DONORS = 10
ZERO = Fraction(0)
BP = 10_000
CAPITAL = 100_000


def observations(outcome):
    """Преобразовать значения из принятого формата без повторного округления"""
    return {
        key: {
            name: Fraction(str(value)) if value is not None else None
            for name, value in row["values"].items()
        }
        for key, row in outcome["rows"].items()
    }


def _sign(number):
    return (number > 0) - (number < 0)


def sources(keys, w, labels, exits, primary):
    """Проверить достижимое покрытие без предположения о сопоставимости"""
    counts = Counter()
    overlaps = {pair: Counter() for pair in PAIRS}
    for key in keys:
        values = labels[key]
        if values[primary] is None:
            available = next((name for name in PRIORITY if values[name] is not None), None)
            if available is not None:
                counts.update(
                    candidates=1, candidate_weight=w[key],
                    exit_candidates=int(exits[key]), exit_candidate_weight=w[key] * exits[key],
                )
                counts[available] += 1
        for left, right in PAIRS:
            a, b = values[left], values[right]
            if a is None or b is None:
                continue
            difference = b - a
            overlaps[left, right].update(
                common=1, equal=int(difference == 0), unequal=int(difference != 0),
                absolute_sum=abs(difference),
                difference_ge_bp=int(abs(difference) * BP >= 1),
                sign_different=int(_sign(a) != _sign(b)),
                opposite=int(_sign(a) * _sign(b) == -1),
            )

    # В rows нет подтверждения общей базы двух поставщиков
    counts["verified"] = 0
    return counts, overlaps


def hidden(day, ticker):
    return sha256(f"{day}|{ticker}|return".encode("utf-8")).digest()[0] < 51


def _median_if_ready(values):
    return median(values) if len(values) >= MIN_DONORS else None


def donor_sample(day, core, labels, exits, series):
    known = {
        ticker: labels[ticker][series] for ticker in core
        if not exits[ticker] and labels[ticker][series] is not None
    }
    masked = {ticker: value for ticker, value in known.items() if hidden(day, ticker)}
    kept = [value for ticker, value in known.items() if ticker not in masked]
    return {
        "masked": masked,
        "blind": _median_if_ready(kept),
        "full": _median_if_ready(list(known.values())),
        "known_count": len(known),
        "retained_count": len(kept),
    }


def blind_errors(keys, w, sample):
    """Сравнить две оценки ровно на тех же скрытых значениях"""
    answer = Counter()
    guess = sample["blind"]
    for ticker in keys:
        truth = sample["masked"].get(ticker)
        if truth is None:
            continue
        weight = w[ticker]
        answer.update(hidden=1, hidden_weight=weight)
        if guess is None:
            continue
        error = guess - truth
        answer.update(
            compared=1, compared_weight=weight,
            changed_weight=weight if guess != 0 else ZERO,
            median_abs=abs(error), zero_abs=abs(truth),
            median_signed=error, zero_signed=-truth,
            median_weighted_abs=weight * abs(error), zero_weighted_abs=weight * abs(truth),
        )
    return answer


def fill_sensitivity(keys, w, labels, exits, result, sample):
    """Условная поправка для пропусков у остающихся меток"""
    series = result["series"]
    missing = [key for key in keys if labels[key][series] is None and not exits[key]]
    weight = sum((w[key] for key in missing), ZERO)
    guess = sample["full"]
    flat = result["flat"]
    usable = guess is not None and flat is not None and bool(missing)
    applied = weight if usable else ZERO
    delta = guess * applied if usable else ZERO
    return {
        "survivor_missing": len(missing),
        "survivor_missing_weight": weight,
        "with_donors": len(missing) if guess is not None else 0,
        "with_donors_weight": weight if guess is not None else ZERO,
        "filled": len(missing) if usable else 0,
        "filled_weight": applied,
        "changed_weight": applied if delta else ZERO,
        "unfilled_survivor_weight": weight - applied,
        "did_change": bool(delta),
        "delta": delta,
        "flat_sign_change": bool(delta) and _sign(flat + delta) != _sign(flat),
        "loss_sign_change": bool(delta)
        and _sign(result["exit_loss"] + delta) != _sign(result["exit_loss"]),
    }
