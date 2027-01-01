"""Парные месячные разности на полном календаре и проверка раскрытия"""

from itertools import combinations
from math import fsum, isclose
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r143.results.sol_1.api import block_indices, bounds
from r172 import feed


BLOCKS = (3, 6, 12)
MIN_SUPPORT = 5
MONTHS = 270
BP = 10_000


def _verdict(stats):
    if min(stats["support"]) < MIN_SUPPORT:
        return "UNKNOWN"
    mean, low, high = (stats[key] for key in ("mean", "low", "high"))
    delta = feed.DELTA
    if mean >= delta and low > 0:
        return "FIRST"
    if mean <= -delta and high < 0:
        return "SECOND"
    if -delta < low and high < delta:
        return "EQUIVALENT"
    return "UNCERTAIN"


def _pair(rows, pair, indices):
    report = feed.counts(rows, pair)
    values = tuple(row["pairs"][pair]["d"] for row in rows)
    feed.require(all(value is not None for value in values), "UNKNOWN - пропуск лог-разности")
    active = tuple(value for value, row in zip(values, rows, strict=True) if row["ready"])
    feed.require(
        all(value == 0 for value, row in zip(values, rows, strict=True) if not row["ready"]),
        "Денежный месяц",
    )
    raw = feed.interval(values, 6)
    mean_active = fsum(active) / len(active) if active else None
    if mean_active is not None:
        feed.require(
            isclose(raw["mean"], mean_active * len(active) / MONTHS, rel_tol=0, abs_tol=1e-14),
            "Тождество двух средних",
        )

    full = np.asarray(values, dtype=float)
    evidence = {}
    report["blocks"] = {}
    for block, samples in indices.items():
        key = str(block)
        estimate = feed.estimate(values, block)
        if estimate is not None:
            (low, high), (low_terms, high_terms) = bounds(values, samples)
            feed.require(
                (round(BP * low, 6), round(BP * high, 6)) == (estimate["low"], estimate["high"]),
                "Сверка границ интервала",
            )
            if min(feed.support(low_terms), feed.support(high_terms)) < MIN_SUPPORT:
                estimate = None
            else:
                evidence[key + ".low"] = low_terms
                evidence[key + ".high"] = high_terms
        report["blocks"][key] = estimate

    report["active_mean"] = None
    if any(value is not None for value in report["blocks"].values()):
        evidence["mean"] = full
    if mean_active is not None and feed.support(active) >= MIN_SUPPORT:
        report["active_mean"] = round(BP * mean_active, 6)
        # Средние выражены числителями при общем знаменателе 270
        if len(active) < MONTHS or "mean" not in evidence:
            evidence["active_mean"] = full * (MONTHS / len(active))
    report["verdict"] = _verdict(raw) if report["blocks"]["6"] is not None else "UNKNOWN"
    return report, evidence


def _rare_differences(terms):
    """Защитить разности открытых величин и остаток BH − BM + HM"""
    hidden = set()
    for (a, left), (b, right) in combinations(terms.items(), 2):
        if feed.support(left - right) < MIN_SUPPORT:
            hidden.update((a, b))

    labels = {label for _, label in terms}
    for label in labels:
        keys = tuple((pair, label) for pair in feed.PAIRS)
        if all(key in terms for key in keys):
            bh, bm, hm = (terms[key] for key in keys)
            if feed.support(bh - bm + hm) < MIN_SUPPORT:
                hidden.update(keys)
    return hidden


def _suppress(result, hidden):
    for pair, label in hidden:
        report = result[pair]
        if label in ("mean", "active_mean"):
            report["active_mean"] = None
            report["blocks"] = dict.fromkeys(report["blocks"])
        else:
            report["blocks"][label.split(".", 1)[0]] = None
        if report["blocks"]["6"] is None:
            report["verdict"] = "UNKNOWN"


def paired(rows):
    """Вернуть согласованные сводки BH, BM и HM без исходных вкладов"""
    rows = tuple(rows)
    feed.require(len(rows) == MONTHS, "Весь календарь")
    indices = {block: block_indices(MONTHS, block) for block in BLOCKS}
    result = {}
    terms = {}
    for pair in feed.PAIRS:
        result[pair], evidence = _pair(rows, pair, indices)
        terms.update({(pair, key): value for key, value in evidence.items()})
    _suppress(result, _rare_differences(terms))
    return result
