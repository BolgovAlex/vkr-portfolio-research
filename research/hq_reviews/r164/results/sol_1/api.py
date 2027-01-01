"""Атрибуция простой разности следующей оценки SPLIT и CUT"""

from math import fsum, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r164 import feed


SIGNS = ("positive", "zero", "negative")
COMPONENTS = ("omitted_return", "fee", "scale", "refund")
MONEY_TOL = 1e-12


def sign(value):
    if value > feed.EPS:
        return "positive"
    if value < -feed.EPS:
        return "negative"
    return "zero"


def _price_root(free, deferred):
    return 10_000 * free / deferred if deferred > 0 else None


def _comparison(entry, bp):
    """Проверить вклад четырех частей при двух ценах одного пакета"""
    full = entry["plans"][0]["split"]
    split = entry["plans"][bp]["split"]
    cut = entry["cut"]
    g, r, cut_value = (entry["G"], entry["R"], entry["cut_net"])
    fee = feed.FEE * cut["missing"]
    scale = (split["A"] - full["A"]) * g
    deferred = split["D"]
    refund = bp / 10_000 * deferred
    feed.require(
        all(isfinite(x) for x in (g, r, cut_value, fee, scale, refund))
        and g > 0 and cut_value > 0 and deferred >= 0
        and cut["missing"] >= 0 and split["A"] <= full["A"] + MONEY_TOL
        and abs(full["P"] - cut["buy"] - cut["missing"]) <= MONEY_TOL
        and abs(cut["cap"] - full["A"] - fee) <= MONEY_TOL,
        "Капитал или комиссия CUT",
    )

    free = feed.value(entry, bp, "split", 0) - cut_value
    worst = feed.value(entry, bp, "split", bp) - cut_value
    feed.require(
        abs(free - fsum((r, -fee, scale, refund))) <= feed.EPS
        and abs(worst - fsum((r, -fee, scale))) <= feed.EPS
        and abs(free - worst - refund) <= feed.EPS and free >= worst,
        "Тождество следующей оценки",
    )
    if free > feed.EPS and worst < -feed.EPS:
        root = _price_root(free, deferred)
        feed.require(root is not None and 0 < root < bp, "Граница второй цены")
    return free, worst, (r, -fee, scale, refund)


def _counts():
    return dict(delayed=0, free=dict.fromkeys(SIGNS, 0), worst=dict.fromkeys(SIGNS, 0), lost_positive=0)


def _add(counters, delayed, free, worst):
    counters["delayed"] += delayed
    counters["free"][free] += 1
    counters["worst"][worst] += 1
    counters["lost_positive"] += free == "positive" and worst != "positive"


def _summaries(rows, *, detail=False):
    overall = {book: {str(bp): _counts() for bp in feed.BPS} for book in feed.BOOKS}
    subset = {}
    components = {}
    if detail:
        subset = {book: {str(bp): _counts() for bp in feed.BPS} for book in feed.BOOKS}
        components = {
            book: {str(bp): {name: dict.fromkeys(SIGNS, 0) for name in COMPONENTS} for bp in feed.BPS}
            for book in feed.BOOKS
        }

    for row in rows:
        for book in feed.BOOKS:
            entry = row["books"][book]
            delayed = bool(entry["delayed"])
            for bp in feed.BPS:
                key = str(bp)
                free, worst, parts = _comparison(entry, bp)
                first, last = sign(free), sign(worst)
                _add(overall[book][key], delayed, first, last)
                if detail:
                    if delayed:
                        _add(subset[book][key], delayed, first, last)
                    for name, value in zip(COMPONENTS, parts, strict=True):
                        components[book][key][name][sign(value)] += 1
    return overall, subset, components


def attribution(rows):
    """Вернуть знаки простых разностей на полном календаре"""
    return _summaries(rows)[0]
