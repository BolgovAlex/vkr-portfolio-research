"""Метрики на общих календарных сечениях R135"""

from dataclasses import dataclass
from math import ceil, floor

import numpy as np

MODELS = ("tenure", "vol_only", "age_vol", "logit")
CONTRASTS = (("logit", "vol_only"), ("logit", "age_vol"), ("logit", "tenure"), ("age_vol", "vol_only"))
SCHEMES = ("equal", "h_buys")
BLOCKS = (6, 3, 12)
REPEATS = 10_000
SEED = 1729
MIN_DATES = 5
DISCLOSURE_GRID = 0.001
BIN_EDGES = (0.2, 0.4, 0.6, 0.8)
CAL_MODELS = ("age_vol", "logit")


@dataclass(frozen=True)
class Month:
    y: np.ndarray
    probabilities: np.ndarray
    buy_weights: np.ndarray | None
    next_ready: bool

    def weights(self, scheme):
        if scheme == "equal":
            return np.full(len(self.y), 1 / len(self.y))
        return self.buy_weights


def buy_weights(order, count):
    x = np.asarray(order["x"], dtype=float)
    c = np.asarray(order["c"], dtype=float)
    if x.shape != (count,) or c.shape != (count,) or not np.isfinite(x - c).all():
        raise ValueError("BUY_WEIGHTS")
    buy = np.maximum(x - c, 0)
    total = buy.sum()
    return buy / total if total > 0 else None


def make_month(row, forecasts):
    labels = np.asarray(row["lost"], dtype=float)
    if labels.ndim != 1 or len(labels) == 0 or not np.isin(labels, (0, 1)).all():
        raise ValueError("LOST_LABELS")
    probabilities = np.stack([forecasts[name] for name in MODELS])
    if (
        probabilities.shape != (len(MODELS), len(labels))
        or not np.isfinite(probabilities).all()
        or np.any(probabilities < 0) or np.any(probabilities > 1)
    ):
        raise ValueError("PROBABILITY_VECTOR")
    next_ready = row["next_ready"]
    if next_ready is None or (not next_ready and not np.all(labels == 1)):
        raise ValueError("NEXT_ADMISSION")
    return Month(labels, probabilities, buy_weights(row["order"], len(labels)), bool(next_ready))


def month_scores(month, scheme):
    weights = month.weights(scheme)
    if weights is None:
        return None
    return (month.probabilities - month.y) ** 2 @ weights


def auc_pairs(month):
    lost = month.y == 1
    count = int(lost.sum()) * int((~lost).sum())
    if not count:
        return None
    positive, negative = month.probabilities[:, lost], month.probabilities[:, ~lost]
    pairs = positive[:, :, None] - negative[:, None, :]
    wins = (pairs > 0).sum(axis=(1, 2)) + 0.5 * (pairs == 0).sum(axis=(1, 2))
    return wins / count, count


def auc_summary(months):
    support = pairs = all_lost = all_stay = refuses = 0
    sums = np.zeros(len(MODELS))
    for month in months:
        if month is None:
            continue
        result = auc_pairs(month)
        if result is None:
            all_lost += int(np.all(month.y == 1))
            all_stay += int(np.all(month.y == 0))
            refuses += int(not month.next_ready)
            continue
        values, count = result
        support += 1
        pairs += count
        sums += values
    return {
        "auc_days": support, "pairs": pairs, "all_lost_days": all_lost, "all_stay_days": all_stay,
        "next_refused_days": refuses, "status": "OK" if support >= MIN_DATES else "UNKNOWN",
    } | {name: float(value / support) if support >= MIN_DATES else None
         for name, value in zip(MODELS, sums, strict=True)}


def circular_indices(dates, block, repeats=REPEATS):
    starts = np.random.default_rng(SEED).integers(0, dates, size=(repeats, ceil(dates / block)))
    return ((starts[:, :, None] + np.arange(block)) % dates).reshape(repeats, -1)[:, :dates]


def bootstrap(series, indices):
    """Пустые календарные даты остаются в блоках и не входят в делитель"""
    samples = series[indices]
    counts = np.isfinite(samples).sum(axis=1)
    keep = counts > 0
    if not keep.any():
        return None, None, 0
    means = np.nansum(samples, axis=1)[keep] / counts[keep]
    a, b = np.quantile(means, [0.025, 0.975], method="linear")
    return float(a), float(b), int(keep.sum())


def as_interval(value):
    lower = floor(value / DISCLOSURE_GRID) * DISCLOSURE_GRID
    return round(lower, 6), round(lower + DISCLOSURE_GRID, 6)


def outer_interval(lower, upper):
    lower = floor(lower / DISCLOSURE_GRID) * DISCLOSURE_GRID
    upper = ceil(upper / DISCLOSURE_GRID) * DISCLOSURE_GRID
    return round(lower, 6), round(upper, 6)


def brier_summary(period, months, keep_private_complement=False):
    """Сводки и интервалы на одних календарях и прогнозах"""
    indices = {block: circular_indices(len(months), block) for block in BLOCKS}
    has_next_admission = np.array([m is not None and m.next_ready for m in months], dtype=bool)
    scores, intervals = [], []
    for scheme in SCHEMES:
        matrix = np.full((len(months), len(MODELS)), np.nan)
        sizes = np.zeros(len(months), dtype=int)
        for i, month in enumerate(months):
            if month is None:
                continue
            values = month_scores(month, scheme)
            if values is not None:
                matrix[i] = values
                sizes[i] = np.count_nonzero(month.weights(scheme))
        admitted = sizes > 0
        for sample in ("all", "next_ready"):
            mask = admitted if sample == "all" else admitted & has_next_admission
            count = int(mask.sum())
            hidden = keep_private_complement or (
                sample == "next_ready" and 0 < int(admitted.sum()) - count < MIN_DATES
            )
            enough = count >= MIN_DATES
            basis = dict(period=period, weight=scheme, sample=sample, days=count, rows=int(sizes[mask].sum()))
            values = matrix[mask].mean(axis=0) if enough and not hidden else [None] * len(MODELS)
            status = "UNKNOWN" if not enough else "ROUNDED_INTERVAL" if hidden else "OK"
            scores.append(basis | {"status": status} | {
                name: float(value) if value is not None else None
                for name, value in zip(MODELS, values, strict=True)
            })
            for left, right in CONTRASTS:
                series = np.where(mask, matrix[:, MODELS.index(left)] - matrix[:, MODELS.index(right)], np.nan)
                delta, disclosure_lower, disclosure_upper = None, None, None
                if enough:
                    center = float(series[mask].mean())
                    if hidden:
                        disclosure_lower, disclosure_upper = as_interval(center)
                    else:
                        delta = center
                for block, blocks in indices.items():
                    low, high, repeats = bootstrap(series, blocks) if enough else (None, None, 0)
                    if hidden and low is not None:
                        low, high = outer_interval(low, high)
                    intervals.append(basis | {
                        "left": left, "right": right, "block": block, "status": status,
                        "delta": delta, "disclosure_lower": disclosure_lower, "disclosure_upper": disclosure_upper,
                        "ci_low": low, "ci_high": high, "valid_repeats": repeats,
                        "planned_repeats": REPEATS,
                    })
    return scores, intervals


def model_components(probabilities, y, weights, dates):
    """Калибровка и тождество Брайера с остатком внутри интервалов"""
    bins = np.searchsorted(BIN_EDGES, probabilities, side="right")
    rate = float(weights @ y)
    uncertainty = rate * (1 - rate)
    check = reliability = resolution = within = 0.0
    raw = float(weights @ ((probabilities - y) ** 2))
    rows = []
    for group in range(5):
        take = bins == group
        w, p, actual = weights[take], probabilities[take], y[take]
        mass = float(w.sum())
        pred = observed = None
        if mass > 0:
            pred, observed = float(w @ p / mass), float(w @ actual / mass)
            reliability += mass * (pred - observed) ** 2
            resolution += mass * (observed - rate) ** 2
            check += float(w @ ((pred - actual) ** 2))
            within += float(w @ ((p - pred) ** 2 - 2 * (p - pred) * (actual - observed)))
        rows.append({
            "bin": group + 1, "days": int(len(np.unique(dates[take]))), "rows": int(take.sum()),
            "mean_predicted": pred, "observed_rate": observed,
            "gap": None if pred is None else observed - pred,
        })
    if abs(raw - (reliability - resolution + uncertainty + within)) > 1e-12 or abs(raw - check - within) > 1e-12:
        raise ValueError("BRIER_DECOMPOSITION")
    return rows, {
        "brier": raw, "reliability": reliability, "resolution": resolution,
        "uncertainty": uncertainty, "within_bin": within,
    }


def calibration(period, months, masked=False):
    rows, components = [], []
    for scheme in SCHEMES:
        parts = []
        for i, month in enumerate(months):
            if month is None:
                continue
            w = month.weights(scheme)
            if w is not None:
                take = w > 0
                parts.append((month.y[take], month.probabilities[:, take], w[take], np.full(int(take.sum()), i)))
        if not parts:
            continue
        dates_count = len(parts)
        y = np.concatenate([part[0] for part in parts])
        p = np.concatenate([part[1] for part in parts], axis=1)
        w = np.concatenate([part[2] for part in parts]) / dates_count
        dates = np.concatenate([part[3] for part in parts])
        scope = {"period": period, "weight": scheme, "days": dates_count, "rows": len(y)}
        parts_by_model = {}
        for model in CAL_MODELS:
            bins, caps = model_components(p[MODELS.index(model)], y, w, dates)
            rows.extend({"period": period, "weight": scheme, "model": model, **row} for row in bins)
            parts_by_model[model] = caps
        parts_by_model["logit_minus_age_vol"] = {
            key: parts_by_model["logit"][key] - parts_by_model["age_vol"][key] for key in parts_by_model["logit"]
        }
        usable = dates_count >= MIN_DATES and not masked
        for model, result in parts_by_model.items():
            public = result if usable else dict.fromkeys(result)
            components.append(scope | {"model": model, "status": "OK" if usable else "UNKNOWN"} | public)
    return rows, components


def publish_calibration(rows):
    groups = {(r["period"], r["weight"], r["model"], r["bin"]): r for r in rows}
    hidden = set()
    for key, row in groups.items():
        period, scheme, model, number = key
        if row["days"] < MIN_DATES:
            hidden.add(key)
        elif period == "full":
            parts = (groups.get((part, scheme, model, number)) for part in ("strict", "late"))
            if any(part is not None and 0 < part["days"] < MIN_DATES for part in parts):
                hidden.add(key)
    # Оставляем минимум две неизвестные ячейки, если ненулевая малая ячейка была одна
    for period, scheme, model in {key[:3] for key in groups}:
        keys = [key for key, row in groups.items() if key[:3] == (period, scheme, model) and row["days"]]
        hidden_used = [key for key in keys if key in hidden]
        candidates = [key for key in keys if key not in hidden]
        if len(hidden_used) == 1 and candidates:
            hidden.add(max(candidates, key=lambda key: (groups[key]["days"], -key[3])))
    keys_hidden = ("mean_predicted", "observed_rate", "gap")
    return [
        row | {"status": "UNKNOWN"} | dict.fromkeys(keys_hidden)
        if key in hidden else row | {"status": "OK"}
        for key, row in groups.items()
    ]
