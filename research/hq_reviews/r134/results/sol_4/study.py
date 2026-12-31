"""Агрегаты прогноза, денежная экспозиция и границы публикации"""

from collections import Counter
from dataclasses import dataclass
from math import floor, fsum

import numpy as np

from r134.results.sol_4.model import Forecaster

MODELS = ("rate", "tenure", "logit")
BOOKS = ("H", "B")
LIMITS = (0.2, 0.4, 0.6, 0.8)
MIN_RELEASE_DATES = 5
DELTA_STEP = 0.001


class Scores:
    def __init__(self):
        self.days = 0
        self.rows = 0
        self.sums = np.zeros(3)
        self.delta = 0.0

    def add(self, y, probabilities):
        errors = np.mean((probabilities - y) ** 2, axis=1)
        self.days += 1
        self.rows += len(y)
        self.sums += errors
        self.delta += errors[2] - errors[1]

    def public(self, small_complement=False):
        result = {
            "days": self.days, "rows": self.rows, "status": "UNKNOWN",
            "rate": None, "tenure": None, "logit": None, "logit_minus_tenure": None,
            "delta_lower": None, "delta_upper": None,
        }
        if self.days < MIN_RELEASE_DATES:
            return result
        delta = self.delta / self.days
        if small_complement:
            edge = floor(delta / DELTA_STEP) * DELTA_STEP
            return result | {
                "status": "ROUNDED_INTERVAL",
                "delta_lower": round(edge, 6), "delta_upper": round(edge + DELTA_STEP, 6),
            }
        result.update(zip(MODELS, self.sums / self.days, strict=True))
        return result | {"status": "OK", "logit_minus_tenure": delta}


@dataclass
class Calibration:
    days: int = 0
    rows: int = 0
    weight: float = 0.0
    predictions: float = 0.0
    observed: float = 0.0

    def add(self, p, y, denominator):
        self.days += 1
        self.rows += len(p)
        self.weight += len(p) / denominator
        self.predictions += fsum(p) / denominator
        self.observed += fsum(y) / denominator

    def public(self, small_complement=False):
        if self.days < MIN_RELEASE_DATES or small_complement:
            return dict(
                days=self.days, rows=self.rows, status="UNKNOWN",
                mean_predicted=None, observed_rate=None, observed_minus_predicted=None,
            )
        predicted, actual = self.predictions / self.weight, self.observed / self.weight
        return dict(
            days=self.days, rows=self.rows, status="OK",
            mean_predicted=predicted, observed_rate=actual, observed_minus_predicted=actual - predicted,
        )


class Window:
    def __init__(self):
        self.all = Scores()
        self.ready = Scores()
        self.cells = {(model, i): Calibration() for model in MODELS for i in range(5)}
        self.outcomes = {group: Counter(days=0, rows=0, exits=0) for group in ("next_ready", "next_refused")}

    def add(self, outcome):
        y, p = outcome.y, outcome.prediction
        group = "next_ready" if outcome.next_ready else "next_refused"
        self.outcomes[group].update(days=1, rows=len(y), exits=int(y.sum()))
        if p.logit is None:
            return
        probabilities = np.stack((p.rate, p.tenure, p.logit))
        self.all.add(y, probabilities)
        if outcome.next_ready:
            self.ready.add(y, probabilities)
        for model, x in zip(MODELS, probabilities, strict=True):
            bins = np.searchsorted(LIMITS, x, side="right")
            for i in np.unique(bins):
                rows = bins == i
                self.cells[model, i].add(x[rows], y[rows], len(y))


def purchase_amounts(books, count):
    purchases = {}
    for book in BOOKS:
        order = books[book]
        nav = order["nav"]
        x = np.asarray(order["x"], dtype=float)
        c = np.asarray(order["c"], dtype=float)
        if (
            x.shape != (count,) or c.shape != (count,)
            or not np.isfinite(x).all() or not np.isfinite(c).all()
            or np.min(x, initial=0) < 0 or np.min(c, initial=0) < 0
            or not np.isfinite(nav) or nav <= 0
        ):
            raise ValueError("BUYING_BASE")
        purchases[book] = np.maximum(0, x - c) * nav
    return purchases


@dataclass
class PurchaseTotals:
    days: int = 0
    with_purchases: int = 0
    denominator_usd: float = 0.0
    without_link_usd: float = 0.0

    def add(self, purchases, labels):
        gross = fsum(purchases)
        self.days += 1
        self.with_purchases += int(gross > 0)
        self.denominator_usd += gross
        self.without_link_usd += fsum(purchases[labels == 1])

    def public(self):
        amount = self.denominator_usd
        available = self.with_purchases >= MIN_RELEASE_DATES and amount > 0
        return {
            "days": self.days, "days_with_purchases": self.with_purchases,
            "status": "OK" if available else "UNKNOWN",
            "share_no_next_link_pct": round(100 * self.without_link_usd / amount, 2) if available else None,
        }


def score_rows(windows):
    full, strict = windows["full"], windows["strict"]
    comparisons = []
    for period, group in windows.items():
        small_extension = period == "full" and 0 < full.all.days - strict.all.days < MIN_RELEASE_DATES
        comparisons.append({"period": period, "sample": "all", **group.all.public(small_extension)})
        small_refusal = 0 < group.all.days - group.ready.days < MIN_RELEASE_DATES
        small_extension = period == "full" and 0 < full.ready.days - strict.ready.days < MIN_RELEASE_DATES
        comparisons.append({
            "period": period, "sample": "next_ready", **group.ready.public(small_refusal or small_extension),
        })
    return comparisons


def calibration_rows(windows):
    result = []
    for period, window in windows.items():
        for model, i in window.cells:
            strict = windows["strict"].cells[model, i]
            cell = window.cells[model, i]
            small_extension = period == "full" and 0 < cell.days - strict.days < MIN_RELEASE_DATES
            result.append({
                "period": period, "model": model, "bin": i + 1,
                "lower": (0.0, *LIMITS)[i], "upper": (*LIMITS, 1.0)[i],
                **cell.public(small_extension),
            })
    return result


def outcome_rows(windows):
    return [
        {"period": period, "next_group": group, **tally}
        for period, window in windows.items()
        for group, tally in window.outcomes.items()
    ]


def record_outcome(outcome, previous_amounts, windows, money, strict_end):
    windows["full"].add(outcome)
    if outcome.prediction.end <= strict_end:
        windows["strict"].add(outcome)
    for book in BOOKS:
        amounts = previous_amounts[book]
        money[book, "all"].add(amounts, outcome.y)
        if outcome.next_ready:
            money[book, "next_ready"].add(amounts, outcome.y)


def study(rows, *, days, names, strict_end):
    scope = dict(signals=0, ready=0, strict_signals=0, strict_ready=0, evaluated=0)
    windows = {period: Window() for period in ("strict", "full")}
    money = {(book, sample): PurchaseTotals() for book in BOOKS for sample in ("all", "next_ready")}
    modes = Counter(dict.fromkeys(("OK", "WARMUP", "ONE_CLASS", "FIT_STOP", "NO_ADMISSION"), 0))
    coverage = dict(ended_origins=0, right_censored_origins=0, right_censored_rows=0, full_evaluated=0)
    engine = Forecaster(names)
    previous_amounts = None
    stops = []
    for expected in days:
        try:
            row = next(rows)
            job = row["job"]
            if job["day"] != expected:
                raise ValueError("SIGNAL_ORDER")
            amounts = purchase_amounts(row["books"], len(job["keys"])) if job["ready"] else None
            prediction, outcome = engine.observe(job)
        except (ValueError, StopIteration, OSError, EOFError, KeyError, TypeError):
            stops.append({"day": expected, "reason": "SIGNAL_STREAM_STOP"})
            break
        ready = job["ready"]
        scope["signals"] += 1
        scope["ready"] += int(ready)
        if job["end"] <= strict_end:
            scope["strict_signals"] += 1
            scope["strict_ready"] += int(ready)
        modes[prediction.status] += 1
        if prediction.status == "FIT_STOP":
            stops.append({"day": prediction.day, "reason": "LOGIT_GRADIENT"})
        if outcome is not None:
            record_outcome(outcome, previous_amounts, windows, money, strict_end)
            coverage["ended_origins"] += 1
        previous_amounts = amounts
    else:
        try:
            if next(rows, None) is not None:
                stops.append({"day": days[-1], "reason": "EXTRA_SIGNAL"})
        except (ValueError, OSError, EOFError):
            stops.append({"day": days[-1], "reason": "SIGNAL_STREAM_END_STOP"})

    last = engine.previous
    if last is not None and last.keys:
        complete = scope["signals"] == len(days)
        coverage["right_censored_origins" if complete else "pending_origins"] = 1
        coverage["right_censored_rows" if complete else "pending_rows"] = len(last.keys)
        coverage["last_signal"] = last.day
        coverage["last_label_status"] = "UNKNOWN"
    coverage["full_evaluated"] = windows["full"].all.days
    scope["evaluated"] = windows["strict"].all.days
    return {
        "status": "STOP" if stops else "OK",
        "scope": scope,
        "forecast_status_counts": dict(modes),
        "coverage": coverage,
        "profile_counts": {"fit_attempts": engine.fit_attempts, "completed_models": modes["OK"]},
        "comparisons": score_rows(windows),
        "calibration": calibration_rows(windows),
        "outcomes": outcome_rows(windows),
        "purchase_exposure": [
            {"book": book, "sample": sample, **bucket.public()} for (book, sample), bucket in money.items()
        ],
        "stops": stops,
        "restrictions": {"portfolio_decisions": "STOP", "execution": "UNKNOWN", "independent_test": "UNKNOWN"},
    }
