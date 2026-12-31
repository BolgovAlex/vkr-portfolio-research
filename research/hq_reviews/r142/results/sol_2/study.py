"""Сверка общего входа до расчета чувствительности"""

from math import fsum, isfinite, prod

from r142 import feed
from r142.results.sol_2.api import deletions, overlap, sign


class Invalid(ValueError):
    """Причина остановки без наблюдений из источника"""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def validate_case(case, counts, n_months):
    x, y = case["x"], case["y"]
    wx, wy, w = (case[name] for name in ("wx", "wy", "w"))
    months, k = case["months"], case["k"]
    n_windows = n_months - feed.YEAR + 1
    require(len(months) == len(k) == len(counts) == n_months, "MONTH_SHAPE")
    require(len(x) == len(y) == n_windows, "WINDOW_SHAPE")
    for ws in (wx, wy, w):
        require(len(ws) == n_windows and all(isfinite(v) and v >= 0 for v in ws)
                and abs(fsum(ws) - 1) <= feed.CHECK, "WINDOW_WEIGHTS")
    require(all(isfinite(v) and v >= 0 for v in k), "MONTH_WEIGHTS")
    require(all((v > 0) == (active > 0) for v, active in zip(k, counts, strict=True)), "MONTH_SUPPORT")
    g = [tuple(row[key] for row in months) for key in ("gx", "gy")]
    for losses, factors in zip((x, y), g, strict=True):
        require(all(isfinite(v) and v > 0 for v in factors), "MONTHLY_MULTIPLIER")
        for i, loss in enumerate(losses):
            # Индекс i сохраняет исходные месяцы i .. i+11
            require(loss == 1 - prod(factors[i:i + feed.YEAR]), "WINDOW_ALIGNMENT")
    gap = feed.average(x, wx) - feed.average(y, wy)
    annual = fsum(v * (a - b) for v, a, b in zip(w, x, y, strict=True))
    monthly = fsum(v * (b - a) for v, a, b in zip(k, *g, strict=True))
    require(abs(gap - annual) <= feed.CHECK and abs(gap - monthly) <= feed.CHECK, "ES_IDENTITY")
    return sign(gap)


def analyze_case(pair, case, n_months):
    counts, disjoint = overlap(case["w"])
    baseline = validate_case(case, counts, n_months)
    signs, histogram, unknown = deletions(case["x"], case["y"])
    opposite = {"negative": "positive", "positive": "negative"}.get(baseline)
    flips = signs[opposite] if opposite else 0
    if unknown:
        status = "UNKNOWN"
    elif baseline == "zero":
        status = "NO_BASELINE_DIRECTION"
    elif flips:
        status = "SIGN_CHANGES"
    elif signs["zero"]:
        status = "EQUALITY_AFTER_REMOVAL"
    else:
        status = "SAME_SIGN"
    summary = dict(pair=pair, baseline_sign=baseline, deletions=len(case["x"]), **signs,
                   strict_flips=flips, unknown=unknown, status=status)
    overlap_summary = dict(pair=pair, positive_windows=sum(v > 0 for v in case["w"]),
                           covered=sum(v > 0 for v in counts), disjoint=disjoint,
                           max_multiplicity=max(counts), reused_months=sum(v > 1 for v in counts))
    return summary, overlap_summary, histogram
