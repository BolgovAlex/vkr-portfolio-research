"""Сигнал до закрытия, затем оценка на наблюдаемом составе"""

from dataclasses import dataclass
from math import fsum, isclose, isfinite, log

import numpy as np
from scipy.stats import rankdata

from r134 import feed

MODELS = ("H", "B", "MID")
WEIGHTS = ("EQUAL", "H", "B")
BOOKS = ("H", "B")
LEVELS = np.array(feed.LEVELS, dtype=np.float64)
BP = 10000.
UNKNOWN = "UNKNOWN"


def require(condition, code):
    if not condition:
        raise ValueError(code)


@dataclass(frozen=True)
class Forecast:
    day: str
    end: str
    n: int
    estimates: np.ndarray | None
    means: np.ndarray | None
    weights: dict
    checks: dict


def prepare(signal):
    """На входе нет z. Все массивы прогнозов и весов готовы до запроса закрытия"""
    job = signal["job"]
    day, end = job["day"], job["end"]
    n = len(job["keys"])
    if not job["ready"]:
        require(not n and signal["nodes"] is None, "CASH_INPUT")
        return Forecast(day, end, 0, None, None, {}, {})

    require(n > 0 and len(set(job["keys"])) == n, "COMPOSITION")
    weights = {"EQUAL": np.full(n, 1/n)}
    scored, means, checks = [], [], {}
    for book in BOOKS:
        x = np.array(signal["books"][book]["x"], dtype=np.float64, copy=True)
        require(x.shape == (n,) and np.isfinite(x).all() and (x >= 0).all(), "WEIGHTS")
        weights[book] = x

        raw = np.asarray(feed.historical(job) if book == "H" else signal["nodes"], dtype=np.float64)
        require(raw.shape == (n, len(LEVELS)) and np.isfinite(raw).all(), "NODES")
        crossings = raw[:, :-1] > raw[:, 1:]
        checks[book] = dict(crossing_rows=int(crossings.any(axis=1).sum()),
                            crossing_pairs=int(crossings.sum()), below_floor=int((raw < -1).sum()))
        # Для сценариев передаются именно исходные узлы, включая пересечения
        scenarios = feed.scenarios(job, raw)
        require(scenarios.shape == (len(job["history"]), n) and len(scenarios) > 0, "SCENARIOS")
        means.append(scenarios.mean(axis=0))
        scored.append(np.maximum(-1., np.sort(raw, axis=1)))
    scored.append((scored[0] + scored[1])/2)
    return Forecast(day, end, n, np.stack(scored), np.stack(means), weights, checks)


def rank_stats(means, actual, known) -> dict:
    """Один и тот же полный поперечный срез для обеих корреляций"""
    if not known.all():
        return dict(status="INCOMPLETE")
    panel = np.vstack((means, actual))
    spread = np.std(panel, axis=1, ddof=0)
    ranks = rankdata(panel, method="average", axis=1)
    centered = ranks - ranks.mean(axis=1, keepdims=True)
    lengths = np.linalg.norm(centered, axis=1)
    flags = [bool(v == 0) for v in lengths]
    result: dict = dict(status="CONSTANT" if any(flags) else "OK",
                        constant=flags, ties=[len(set(arr)) < len(arr) for arr in panel],
                        spread=spread)
    if not any(flags):
        standard = centered / lengths[:, None]
        result["rho"] = np.clip(standard[:2] @ standard[2], -1, 1)
    return result


def compare(estimates, actual, known, weights) -> dict:
    """Для всех трех моделей один и тот же знаменатель внутри схемы взвешивания"""
    w = weights[known]
    positive = w > 0
    mass, missing = fsum(w), fsum(weights[~known])
    total = mass + missing
    result: dict = dict(positive=int(positive.sum()), total=total, missing=missing,
                        missing_share=missing/total if total else None, known=mass)
    if not mass:
        return dict(result, status=UNKNOWN)
    w = w / mass
    u = actual[known, None] - estimates[:, known, :]
    losses = u * (LEVELS - (u < 0))
    loss = np.einsum("i,mij->mj", w, losses)
    hits = np.einsum("i,mij->mj", w, u <= 0)
    # Когда факт между прогнозами, скидка полусуммы равна половине
    # расстояния от факта до ближайшего края, иначе нулю
    bridge = np.where((u[0] < 0) != (u[1] < 0),
                      np.minimum(abs(u[0]), abs(u[1]))/2, 0.)
    saving = w @ bridge
    require(np.allclose(loss[2] + saving, (loss[0]+loss[1])/2,
                        rtol=2e-13, atol=1e-14), "MIDPOINT")
    return dict(result, status="OK", loss=loss, hits=hits, saving=saving)


def finish(forecast, close) -> dict:
    require((forecast.day, forecast.end) == (close["day"], close["end"]), "CLOSE_DATE")
    raw = close["actual"]
    require(len(raw) == forecast.n, "ACTUAL_COUNT")
    require(all(v is None or (isfinite(v) and v >= -1) for v in raw), "ACTUAL")
    # Для результата счета FLAT уже выполнен внутри feed, включая денежные месяцы
    nav, logs = {}, {}
    for b in BOOKS:
        book = close["books"][b]
        nav[b] = float(book["nav"])
        multiplier = float(book["multiplier"])
        require(isfinite(nav[b]) and nav[b] > 0 and isfinite(multiplier) and multiplier > 0, "CAPITAL")
        logs[b] = log(multiplier)
    log_gap = BP * (logs["B"] - logs["H"])
    row = dict(day=forecast.day, end=forecast.end, n=forecast.n, nav=nav, log_gap=log_gap,
               checks=forecast.checks)
    if not forecast.n:
        return row

    known = np.array([v is not None for v in raw])
    actual = np.asarray(raw, dtype=float)
    scores = {w:compare(forecast.estimates, actual, known, forecast.weights[w]) for w in WEIGHTS}
    for b in BOOKS:
        require(isclose(scores[b]["missing"], close["books"][b]["missing_weight"],
                        abs_tol=0., rel_tol=1e-14), "MISSING_WEIGHT")
    return dict(row, observed=int(known.sum()), scores=scores,
                rank=rank_stats(forecast.means, actual, known))


def collect(events):
    """В памяти между датами остаются только месячные статистики без меток"""
    stream = iter(events)
    for tag, signal in stream:
        require(tag == "signal", "SIGNAL_ORDER")
        frozen = prepare(signal)
        after = next(stream, None)
        if after is None or after[0] != "close":
            raise ValueError("CLOSE_ORDER")
        yield finish(frozen, after[1])
