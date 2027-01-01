"""Парные сравнения следующих оценок на фиксированных состояниях R164"""

from dataclasses import dataclass
from math import isclose, isfinite, log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r164 import feed

CALENDAR = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
CONTROLS = ("cut", "wait", "full")
BLOCKS = (3, 6, 12)


@dataclass(frozen=True, slots=True)
class Mark:
    split: float
    wait: float
    cut: float
    logs: dict

    @property
    def cut_difference(self):
        return self.split - self.cut

    @property
    def wait_wins(self):
        return self.wait - self.split > feed.EPS


def at_price(entry, bp, z):
    """Месячная оценка и сверка каждого парного логарифма через FULL"""
    split = feed.value(entry, bp, "split", z)
    wait = feed.value(entry, bp, "wait", z)
    full = feed.value(entry, 0, "split", 0)
    cut = entry["cut_net"]
    feed.require(all(isfinite(value) and value > 0 for value in (split, wait, full, cut)),
                 "Неположительная или неизвестная следующая оценка")
    logs = {name: feed.contrast(entry, bp, name, z) for name in CONTROLS}
    for control, value in (("cut", cut), ("wait", wait)):
        through_full = logs["full"] + log(full / value)
        feed.require(isclose(logs[control], through_full, rel_tol=0.0, abs_tol=feed.EPS),
                     "Логарифмическая связь через FULL")
    return Mark(split, wait, cut, logs)


def both_prices(entry, bp):
    """Два исхода одного и того же плана с проверкой возврата остатка"""
    free = at_price(entry, bp, 0)
    worst = at_price(entry, bp, bp) if bp else free
    for rule in ("split", "wait"):
        unused = bp / 10000 * entry["plans"][bp][rule]["D"]
        returned = getattr(free, rule) - getattr(worst, rule)
        feed.require(isclose(returned, unused, rel_tol=0.0, abs_tol=feed.EPS),
                     "Возврат запаса по цене")
    return free, worst


def classify(interval):
    if min(interval["support"]) < 5:
        return "UNKNOWN"
    mean, low, high = (interval[k] for k in ("mean", "low", "high"))
    delta = feed.DELTA
    if mean >= delta and low > 0:
        return "ADVANTAGE"
    if mean <= -delta and high < 0:
        return "CONTROL_ADVANTAGE"
    if -delta < low and high < delta:
        return "CLOSE"
    return "INCONCLUSIVE"


def _status(marks, control, block=6):
    interval = feed.interval(tuple(p.logs[control] for p in marks), block)
    feed.require(interval["n"] == len(CALENDAR), "Длина парного ряда")
    return classify(interval)


def _counts(free, worst):
    return {
        "positive": sum(p.cut_difference > feed.EPS for p in worst),
        "negative": sum(p.cut_difference < -feed.EPS for p in worst),
        "cheaper_wait_wins": sum(p.wait_wins for p in free),
    }


def _comparison(entries, delayed, bp):
    free, worst = zip(*(both_prices(e, bp) for e in entries), strict=True)
    threshold = {name: _status(worst, name) for name in CONTROLS}
    base = {
        "delayed": sum(delayed),
        "cut": threshold["cut"],
        "wait": threshold["wait"],
        **_counts(free, worst),
    }
    details = {
        "cut_blocks": {str(n): _status(worst, "cut", n) for n in BLOCKS if n != 6},
        "full_at_limit": threshold["full"],
        "at_mark": {name: _status(free, name) for name in CONTROLS} if bp else threshold,
        "delayed_counts": _counts(
            tuple(x for x, active in zip(free, delayed, strict=True) if active),
            tuple(x for x, active in zip(worst, delayed, strict=True) if active),
        ),
        "scale_reversal": sum(
            p.wait_wins
            and e["plans"][bp]["split"]["A"] - e["plans"][bp]["wait"]["A"] > feed.EPS
            for p, e in zip(free, entries, strict=True)
        ),
    }
    return base, details


def evaluate(rows):
    """Обязательные поля и дополнительные статусы совместной проверки"""
    rows = tuple(rows)
    feed.require(tuple((r["day"], r["end"]) for r in rows) == CALENDAR,
                 "Календарь R164")
    result, checks = {}, {}
    for book in feed.BOOKS:
        entries = tuple(r["books"][book] for r in rows)
        delayed = tuple(bool(e["delayed"]) for e in entries)
        result[book], checks[book] = {}, {}
        for bp in feed.BPS:
            result[book][str(bp)], checks[book][str(bp)] = _comparison(entries, delayed, bp)
    return result, checks


def growth(rows):
    """Статусы и счетчики Sol 2 по контракту R164"""
    return evaluate(rows)[0]
