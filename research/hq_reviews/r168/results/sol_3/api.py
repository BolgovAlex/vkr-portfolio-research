"""Ошибка Брайера на одних и тех же позициях M"""

from bisect import bisect_right
from fractions import Fraction as Q
from itertools import combinations, product

from r168 import feed

THRESHOLDS = {"loss5": -0.05, "nonpositive": 0.0}
MEASURES = ("gain", "pure", "diversity")
EPS = Q(str(feed.EPS))
MIN_MONTHS = 5


def _probabilities(samples, cut, fee=0):
    key = (lambda value: value + fee) if fee else None
    probabilities = {
        law: Q(bisect_right(samples[law], cut, key=key), len(samples[law]))
        for law in feed.LAWS
    }
    feed.require(
        probabilities["MIX"] == (probabilities["H"] + probabilities["B"]) / 2,
        "STOP_MIX",
    )
    return probabilities


def _parts(p, observed):
    h, b, mix = (p[law] for law in feed.LAWS)
    error_h = (h - observed) ** 2
    pure = error_h - (b - observed) ** 2
    gain = error_h - (mix - observed) ** 2
    diversity = (h - b) ** 2 / 4
    feed.require(gain == pure / 2 + diversity, "STOP_BRIER_IDENTITY")
    return dict(gain=gain, pure=pure, diversity=diversity)


def _supported(days, values):
    return len({day for day, v in zip(days, values, strict=True) if abs(v) > EPS}) >= MIN_MONTHS


def _contrast_supported(days, a, b):
    return _supported(days, (x - y for x, y in zip(a, b, strict=True)))


def _public_scores(days, columns):
    safe = {
        name: all(_supported(days, v) for v in group.values())
        and all(_contrast_supported(days, a, b) for a, b in combinations(group.values(), 2))
        for name, group in columns.items()
    }
    if all(safe.values()) and not all(
        _contrast_supported(days, a, b)
        for a, b in product(columns["loss5"].values(), columns["nonpositive"].values())
    ):
        safe = dict.fromkeys(columns, False)

    return {
        name: {
            measure: float(round(sum(values, Q(0)) / len(days), 8)) if safe[name] else None
            for measure, values in group.items()
        }
        for name, group in columns.items()
    }


def probability(rows):
    """Публичное сравнение с точными вероятностями и проверкой опоры"""
    columns = {name: {measure: [] for measure in MEASURES} for name in THRESHOLDS}
    changed = {name: dict.fromkeys(("actual", *feed.LAWS), 0) for name in THRESHOLDS}
    alerts = dict.fromkeys(feed.LAWS, 0)
    days = []
    calendar = events = 0
    for row in rows:
        calendar += 1
        if not row["ready"]:
            continue
        days.append(row["day"])
        entry = row["books"]["M"]
        samples, y, fee = entry["samples"], entry["y"], entry["fee"]
        gross_y = y + fee
        events += y <= THRESHOLDS["loss5"]

        for name, cut in THRESHOLDS.items():
            observed = y <= cut
            p = _probabilities(samples, cut)
            gross_p = _probabilities(samples, cut, fee)
            for measure, value in _parts(p, observed).items():
                columns[name][measure].append(value)
            changed[name]["actual"] += observed != (gross_y <= cut)
            for law in feed.LAWS:
                changed[name][law] += p[law] != gross_p[law]
                if name == "loss5":
                    alerts[law] += 10 * p[law] >= 1

    scores = _public_scores(days, columns)
    scores["loss5"]["alerts"] = alerts
    return dict(calendar=calendar, active=len(days), events=events, scores=scores, changed=changed)
