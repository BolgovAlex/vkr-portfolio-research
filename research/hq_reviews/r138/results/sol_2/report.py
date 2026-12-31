"""Парные интервалы, критерии и защита публикуемых средних"""

from math import fsum, log1p

import numpy as np

from r138 import feed
from r138.results.sol_2 import study


BP = 10_000
DELTA = log1p(0.005) / 12
BLOCKS = (6, 3, 12)
SEED = 1729
REPEATS = 10_000
PRIMARY = ("simple/retain", "robust", "growth")
BASELINE = ("retain/radial", "robust", "growth")
SIMPLE = ("simple/radial", "robust", "growth")
MODELS = tuple(("robust/control", name, "growth") for name in study.CONTROLS)


def mean(values):
    seen = [v for v in values if v is not None]
    return fsum(seen) / len(seen) if seen else None


def bp(value):
    return None if value is None else round(BP * float(value), 6)


def broad(values):
    """Проверить малый остаток также после удаления постоянного уровня"""
    ordered = np.sort([v for v in values if v is not None])
    if np.count_nonzero(np.abs(ordered) > feed.TOL) < 5:
        return False
    cluster = np.searchsorted(ordered, ordered + 2 * feed.TOL, side="right") - np.arange(len(ordered))
    return len(ordered) - int(cluster.max()) >= 5


class Release:
    def __init__(self, months):
        self.basis = [np.ones(months)] if months else []

    def allow(self, values, contributors=None):
        if not broad(values if contributors is None else contributors):
            return False
        vector = np.array([0.0 if v is None else v for v in values], dtype=np.float64)
        vector /= np.max(np.abs(vector))
        matrix = np.vstack([*self.basis, vector])
        dimension = np.linalg.matrix_rank(matrix, tol=1e-9)
        if dimension > len(self.basis):
            # Линейное вычитание с учетом константы проверяется на пяти частях
            if any(np.linalg.matrix_rank(matrix[:, group::5], tol=1e-9) != dimension for group in range(5)):
                return False
            self.basis.append(vector)
        return True


def counts(values):
    observed = [v for v in values if v is not None]
    wins = sum(v > 0 for v in observed)
    losses = sum(v < 0 for v in observed)
    return dict(pairs=len(observed), unknown=len(values) - len(observed), positive=wins, negative=losses,
                zero=len(observed) - wins - losses)


def identity(key):
    return dict(contrast=key[0], target=key[1], metric=key[2])


def prior_safe(key, series_values):
    """Учесть уже известное сравнение retain с radial из R137"""
    pair, target, metric = key
    if pair not in ("simple/retain", "simple/radial"):
        return True
    reference = series_values["retain/radial", target, metric]
    if len(reference) != study.COUNTS["STRICT"] or None in reference:
        return True
    sign = 1 if pair == "simple/retain" else -1
    residue = [fsum((0.0 if a is None else a, sign * b))
               for a, b in zip(series_values[key], reference, strict=True)]
    return not any(residue) or broad(residue)


def aggregate(key, series_values, release):
    values = series_values[key]
    public = prior_safe(key, series_values) and release.allow(values)
    n = counts(values)
    return dict(**identity(key), **n, mean_bps=bp(mean(values)) if public else None,
                status="OK" if public else "WITHHELD" if n["pairs"] else "UNKNOWN")


def late_row(key, values):
    n = counts(values)
    if not n["pairs"]:
        sign = "UNKNOWN"
    elif n["zero"] == n["pairs"]:
        sign = "ZERO"
    elif not broad(values):
        sign = "WITHHELD"
    else:
        average = mean(values)
        sign = "POSITIVE" if average > 0 else "NEGATIVE" if average < 0 else "ZERO"
    return dict(**identity(key), **n, sign=sign)


def series(rows):
    metrics = {}
    for name in study.TARGETS:
        for lhs, rhs in study.METHOD_PAIRS:
            for metric in study.METRICS:
                metrics[f"{lhs}/{rhs}", name, metric] = [row.comparisons[name, lhs, rhs][metric] for row in rows]
    for name in study.CONTROLS:
        for metric in ("growth", "investment", "turnover"):
            metrics["robust/control", name, metric] = [row.controls[name][metric] for row in rows]
    return metrics


def tail_weighted(losses):
    """Умножить потери на веса с общей массой в число известных месяцев"""
    ordered = sorted((i for i, v in enumerate(losses) if v is not None), key=losses.__getitem__, reverse=True)
    full, edge = divmod(len(ordered), 20)
    weighted = [None if v is None else 0.0 for v in losses]
    selected = ordered[:full + bool(edge)]
    for i in ordered[:full]:
        weighted[i] = 20 * losses[i]
    if edge:
        weighted[ordered[full]] = edge * losses[ordered[full]]
    return weighted, [losses[i] for i in selected]


def tails(strict, release):
    common = [all(value is not None for value in row.losses.values()) for row in strict]
    for method in feed.METHODS:
        losses = [row.losses[method] if ok else None for row, ok in zip(strict, common, strict=True)]
        weights, selected = tail_weighted(losses)
        n = sum(common)
        public = release.allow(weights, contributors=selected)
        yield dict(method=method, pairs=n, unknown=len(strict) - n, tail_mass_months=n / 20,
                   contributors=len(selected), nonzero_contributors=sum(v != 0 for v in selected),
                   losing_contributors=sum(v > 0 for v in selected),
                   mean_tail_loss_bps=bp(mean(weights)) if public else None,
                   status="OK" if public else "WITHHELD" if n else "UNKNOWN")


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


def estimates(values, public):
    for length in BLOCKS:
        keys = (PRIMARY, SIMPLE, BASELINE, *MODELS) if length == 6 else (PRIMARY,)
        n = len(values[PRIMARY])
        draws = circular(n, length) if n == study.COUNTS["STRICT"] else None
        for key in keys:
            sample = values[key]
            lo, hi, used = (None, None, 0) if draws is None else quantiles(sample, draws)
            exposed = used and key in public
            row = dict(**identity(key), block_months=length, calendar_months=study.COUNTS["STRICT"],
                       pairs=counts(sample)["pairs"], effective_repeats=used,
                       lower_bps=bp(lo) if exposed else None, upper_bps=bp(hi) if exposed else None,
                       status="OK" if exposed else "WITHHELD" if used else "UNKNOWN")
            yield key, row, (lo, hi)


def decisions(values, intervals):
    def complete(key):
        return (len(values[key]) == study.COUNTS["STRICT"] and None not in values[key] and
                intervals.get(key, (None, None))[0] is not None)

    def verdict(key):
        if not complete(key):
            return "UNKNOWN"
        average = mean(values[key])
        lo, hi = intervals[key]
        if average >= DELTA and lo > 0:
            return "LEFT_SUPERIOR"
        if average <= -DELTA and hi < 0:
            return "RIGHT_SUPERIOR"
        return "UNDETERMINED"

    equivalence = "UNKNOWN"
    if complete(PRIMARY):
        lo, hi = intervals[PRIMARY]
        equivalence = "PASS" if lo > -DELTA and hi < DELTA else "NOT_ESTABLISHED"
    history, half = (verdict(key) for key in MODELS[:2])
    joint = "UNKNOWN" if "UNKNOWN" in (history, half) else "PASS" if history == half == "LEFT_SUPERIOR" else "REJECT"
    return dict(equivalence=equivalence, growth_superiority=verdict(PRIMARY), simple_vs_radial=verdict(SIMPLE),
                retain_vs_radial=verdict(BASELINE), ml_vs_history=history, ml_vs_half=half, ml=joint)


def preserved_share(rows, pairs):
    selected = {k: pairs[k] for k in (SIMPLE, BASELINE)}
    n = sum(all(v is not None for v in vals) for vals in zip(rows[SIMPLE], rows[BASELINE], strict=True))
    out = dict(pairs=n, percent=None, status="UNKNOWN")
    if n != study.COUNTS["STRICT"]:
        return out
    denominator = mean(rows[BASELINE])
    if denominator <= 0:
        out["status"] = "NONPOSITIVE_BASELINE"
    elif any(r["mean_bps"] is None for r in selected.values()):
        out["status"] = "WITHHELD"
    else:
        out.update(percent=round(100 * mean(rows[SIMPLE]) / denominator, 3), status="OK")
    return out


def build(rows, issue):
    strict = [r for r in rows if r.end <= feed.STRICT_END]
    late = [r for r in rows if r.end > feed.STRICT_END]
    values = series(strict)
    release = Release(len(strict))
    # Главные эффекты и хвост получают приоритет перед вторичными средними
    primary = (BASELINE, PRIMARY, SIMPLE, *MODELS[:2])
    published = {key: aggregate(key, values, release) for key in primary}
    tail = list(tails(strict, release))
    for key in values:
        if key not in published:
            published[key] = aggregate(key, values, release)
    public = {key for key, row in published.items() if row["status"] == "OK"}
    cis = list(estimates(values, public))
    base_block = {k: raw for k, r, raw in cis if r["block_months"] == 6}
    return dict(
        scope=dict(signals=len(rows), ready=sum(r.ready for r in rows), strict_signals=len(strict),
                   strict_ready=sum(r.ready for r in strict)),
        status="STOP" if issue else "OK_CONDITIONAL", stop=issue,
        execution="STOP", independent_validation="UNKNOWN", annual_risk="UNKNOWN",
        strict=dict(common_refusals=sum(not r.ready for r in strict),
                    validated_packages=len(strict) * len(feed.RULES) * len(feed.METHODS),
                    validated_exposure_bounds=len(strict) * len(feed.RULES)),
        experiment=dict(feed_passes=1, new_optimizer_calls=0, new_sequential_policies=0, seed=SEED, repeats=REPEATS,
                        block_months=list(BLOCKS), strict_end=feed.STRICT_END, fee_bps=bp(feed.FEE),
                        adverse_price_bps=bp(feed.SHIFT)),
        threshold_bps=bp(DELTA), decision=decisions(values, base_block),
        preserved_effect=preserved_share(values, published),
        pairs=list(published.values()), intervals=[r for _, r, _ in cis], tails=tail,
        late=[late_row(k, v) for k, v in series(late).items() if k[2] in ("growth", "investment", "turnover")],
    )
