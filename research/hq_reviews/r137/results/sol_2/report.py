"""Строгие парные метрики и безопасные агрегаты"""

from math import fsum, log1p

import numpy as np

from r137 import feed
from r137.results.sol_2 import study


BP = 10_000
DELTA = log1p(0.005) / 12
BLOCKS = (6, 3, 12)
SEED = 1729
REPEATS = 10_000


class Release:
    """Числовые строки не должны выделять меньше пяти дат разностью"""

    def __init__(self):
        self.basis = []

    def allow(self, values):
        vector = np.array([0.0 if v is None else v for v in values], dtype=np.float64)
        if np.count_nonzero(np.abs(vector) > feed.TOL) < 5:
            return False
        vector /= np.max(np.abs(vector))
        matrix = np.vstack([*self.basis, vector])
        dimension = np.linalg.matrix_rank(matrix, tol=1e-9)
        if dimension > len(self.basis):
            # В пяти непересекающихся группах сохраняется то же строковое ядро
            if any(np.linalg.matrix_rank(matrix[:, group::5], tol=1e-9) != dimension for group in range(5)):
                return False
            self.basis.append(vector)
        return True


def mean(values):
    observed = [v for v in values if v is not None]
    return fsum(observed) / len(observed) if observed else None


def bp(value):
    return round(BP * float(value), 6) if value is not None else None


def counts(values):
    observed = [v for v in values if v is not None]
    wins = sum(v > 0 for v in observed)
    losses = sum(v < 0 for v in observed)
    return dict(pairs=len(observed), unknown=len(values) - len(observed), positive=wins, negative=losses,
                zero=len(observed) - wins - losses)


def aggregate(values, release):
    sizes = counts(values)
    public = release.allow(values)
    return dict(**sizes, mean_bps=bp(mean(values)) if public else None,
                status="OK" if public else "WITHHELD" if sizes["pairs"] else "UNKNOWN")


def late_row(values):
    sizes = counts(values)
    if not sizes["pairs"]:
        sign = "UNKNOWN"
    elif 0 < sizes["positive"] + sizes["negative"] and sum(v is not None and abs(v) > feed.TOL for v in values) < 5:
        sign = "WITHHELD"
    else:
        average = mean(values)
        sign = "POSITIVE" if average > 0 else "NEGATIVE" if average < 0 else "ZERO"
    return dict(**sizes, sign=sign)


def circular(n, length):
    starts = np.random.default_rng(SEED).integers(0, n, size=(REPEATS, (n + length - 1) // length))
    return ((starts[:, :, None] + np.arange(length)) % n).reshape(REPEATS, -1)[:, :n]


def quantiles(values, draws):
    present = np.array([v is not None for v in values])
    numeric = np.array([0.0 if v is None else v for v in values], dtype=np.float64)
    sizes = present[draws].sum(axis=1)
    valid = sizes > 0
    if not np.any(valid):
        return None, None, 0
    sums = numeric[draws].sum(axis=1)
    lo, hi = np.quantile(sums[valid] / sizes[valid], (0.025, 0.975), method="linear")
    return float(lo), float(hi), int(valid.sum())


def tail_weighted(values):
    """Сумма вектора, деленная на n, дает среднее ровно нижних 5%"""
    observed = sorted((i for i, value in enumerate(values) if value is not None), key=values.__getitem__)
    whole, part = divmod(len(observed), 20)
    result = [None if v is None else 0.0 for v in values]
    for i in observed[:whole]:
        result[i] = 20 * values[i]
    if part:
        i = observed[whole]
        result[i] = part * values[i]
    return result


def series(months):
    result = {}
    for name in study.TARGETS:
        for mode in feed.MODES:
            for metric in study.METRICS:
                result["retain/radial", name, mode, metric] = [r.pairs[name, mode][metric] for r in months]
    for name in study.CONTROLS:
        for mode in feed.MODES:
            for metric in ("growth", "turnover"):
                result["robust/control", name, mode, metric] = [r.models[name, mode][metric] for r in months]
    return result


def decomposition(strict, release):
    common = [all(r.legs[key]["growth"] is not None for key in study.LEGS) for r in strict]
    for left, right in (*study.LEGS[1:], study.LEGS[0]):
        for metric in (*study.COMPONENTS, "investment", "turnover"):
            values = [row.legs[left, right][metric] if ok else None for row, ok in zip(strict, common, strict=True)]
            yield dict(left=left, right=right, metric=metric, **aggregate(values, release))


def risk(strict, release):
    common = [all(v is not None for v in row.growth.values()) for row in strict]
    for method in ("retain", "radial", "matched"):
        values = [row.growth[method] if ok else None for row, ok in zip(strict, common, strict=True)]
        sizes = counts(values)
        tail = tail_weighted(values)
        public = release.allow(tail)
        yield dict(method=method, **sizes, tail_mass_months=sizes["pairs"] / 20,
                   negative_share=round(sizes["negative"] / sizes["pairs"], 6) if sizes["pairs"] else None,
                   lower_5_bps=bp(mean(tail)) if public else None,
                   tail_status="OK" if public else "WITHHELD" if sizes["pairs"] else "UNKNOWN")


def estimates(pairs, public):
    names = [("retain/radial", *study.MAIN, m) for m in ("investment", "growth")]
    names.extend(("robust/control", n, "delayed", m) for n in study.CONTROLS for m in ("growth", "turnover"))
    for length in BLOCKS:
        n = len(pairs[names[0]])
        draws = circular(n, length) if n == study.COUNTS["STRICT"] else None
        for key in names if length == 6 else names[:2]:
            series_values = pairs[key]
            lo, hi, used = (None, None, 0) if draws is None else quantiles(series_values, draws)
            exposed = used and key in public
            row = dict(contrast=key[0], target=key[1], mode=key[2], metric=key[3], block_months=length,
                       calendar_months=study.COUNTS["STRICT"], pairs=counts(series_values)["pairs"],
                       repeats=used, lower_bps=bp(lo) if exposed else None, upper_bps=bp(hi) if exposed else None,
                       status="OK" if exposed else "WITHHELD" if used else "UNKNOWN")
            yield row, lo


def decision(pairs, raw_lower):
    invest = ("retain/radial", *study.MAIN, "investment")
    growth = (*invest[:3], "growth")

    def complete(key):
        return len(pairs[key]) == study.COUNTS["STRICT"] and None not in pairs[key] and raw_lower.get(key) is not None

    def positive(key):
        if not complete(key):
            return "UNKNOWN"
        return "PASS" if mean(pairs[key]) >= DELTA and raw_lower[key] > 0 else "REJECT"

    advance = "UNKNOWN"
    if complete(invest) and complete(growth):
        advance = "PASS" if raw_lower[invest] > 0 and raw_lower[growth] > -DELTA else "REJECT"
    history = positive(("robust/control", "history", "delayed", "growth"))
    half = positive(("robust/control", "half", "delayed", "growth"))
    joint = "UNKNOWN" if "UNKNOWN" in (history, half) else "PASS" if history == half == "PASS" else "REJECT"
    return dict(advance=advance, growth_superiority=positive(growth),
                ml_vs_history=history, ml_vs_half=half, ml=joint)


def build(rows, issue):
    strict = [r for r in rows if r.end <= feed.STRICT_END]
    late = [r for r in rows if r.end > feed.STRICT_END]
    strict_series = series(strict)
    release = Release()
    main_rows = []
    public = set()
    for key, values in strict_series.items():
        contrast, target, mode, metric = key
        row = dict(contrast=contrast, target=target, mode=mode, metric=metric, **aggregate(values, release))
        row["strict_beyond_tolerance"] = sum(v is not None and v > feed.TOL for v in values)
        if row["status"] == "OK":
            public.add(key)
        main_rows.append(row)
    cis = list(estimates(strict_series, public))
    lowers = {(r["contrast"], r["target"], r["mode"], r["metric"]): lo
              for r, lo in cis if r["block_months"] == 6}
    late_rows = [dict(contrast=k[0], target=k[1], mode=k[2], metric=k[3], **late_row(v))
                 for k, v in series(late).items()]
    # При нарушении условия максимума строгая строка не принимается в study.read
    return dict(
        scope=dict(signals=len(rows), ready=sum(r.ready for r in rows), strict_signals=len(strict),
                   strict_ready=sum(r.ready for r in strict)),
        status="STOP" if issue else "OK_CONDITIONAL", stop=issue,
        execution="STOP", independent_validation="UNKNOWN", annual_risk="UNKNOWN",
        strict=dict(validated_packages=len(strict) * len(feed.MODES) * len(feed.RULES) * len(feed.METHODS),
                    certified_retains=len(strict) * len(feed.MODES) * len(feed.RULES),
                    common_refusals=sum(not r.ready for r in strict)),
        threshold_bps=bp(DELTA), decision=decision(strict_series, lowers),
        experiment=dict(feed_passes=1, new_optimizer_calls=0, new_sequential_policies=0, seed=SEED, repeats=REPEATS,
                        block_months=list(BLOCKS), strict_end=feed.STRICT_END,
                        fee_bps=bp(feed.FEE), adverse_price_bps=bp(feed.SHIFT)),
        pairs=main_rows, decomposition=list(decomposition(strict, release)), risk=list(risk(strict, release)),
        intervals=[r for r, _ in cis], late=late_rows,
    )
