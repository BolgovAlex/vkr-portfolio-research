"""Квантили, потери и соседство нарушений на фиксированных позициях M"""

from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r168 import feed


LEVELS = (5, 50)
MIN_SUPPORT = 5


def _measure(samples, fact, pct):
    rank = (pct * len(samples) + 99) // 100
    quantile = samples[rank - 1]
    delta = fact - quantile
    below = fact < quantile
    loss = ((pct - 100 * below) / 100) * delta
    return below, fact == quantile, loss


def _has_support(values):
    return sum(abs(value) > feed.EPS for value in values) >= MIN_SUPPORT


def _public_gains(gains):
    allowed = {pct: _has_support(gains[pct]) for pct in LEVELS}
    difference = (median - tail for tail, median in zip(gains[5], gains[50], strict=True))
    if all(allowed.values()) and not _has_support(difference):
        return dict.fromkeys(LEVELS)
    return {
        pct: round(fsum(gains[pct]) / len(gains[pct]) * 10_000, 6) if allowed[pct] else None
        for pct in LEVELS
    }


def quantiles(rows):
    """Вернуть календарь, число фиксированных событий и сводки квантилей"""
    levels = {
        str(pct): {law: dict(below=0, tied=0) for law in feed.LAWS}
        for pct in LEVELS
    }
    for counts in levels["5"].values():
        counts["adjacent"] = 0

    calendar = active = events = 0
    gains = {pct: [] for pct in LEVELS}
    previous_below = set()
    for row in rows:
        calendar += 1
        if not row["ready"]:
            previous_below.clear()
            continue

        active += 1
        book = row["books"]["M"]
        fact = book["y"]
        events += fact <= -0.05
        current_below = set()
        for pct in LEVELS:
            losses = {}
            for law in feed.LAWS:
                below, tied, losses[law] = _measure(book["samples"][law], fact, pct)
                counts = levels[str(pct)][law]
                counts["below"] += below
                counts["tied"] += tied
                if pct == 5 and below:
                    current_below.add(law)
                    counts["adjacent"] += law in previous_below
            gains[pct].append(losses["H"] - losses["MIX"])
        previous_below = current_below

    for pct, value in _public_gains(gains).items():
        levels[str(pct)]["gain"] = value
    return dict(calendar=calendar, active=active, events=events, quantiles=levels)
