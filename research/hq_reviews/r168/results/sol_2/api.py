"""Предупреждения о месячной потере в книге M"""

from dataclasses import dataclass
from fractions import Fraction
from math import isfinite

LAWS = ("H", "B", "MIX")
LOSS_LEVEL = Fraction(-1, 20)
ALERT_LEVEL = Fraction(1, 10)
MISS_COST = 9


@dataclass(frozen=True, slots=True)
class Tail:
    count: int
    total: int

    @property
    def probability(self):
        return Fraction(self.count, self.total)


def loss_event(value):
    """Потеря ровно 5% относится к событию, без допуска вокруг границы"""
    if isinstance(value, float) and isfinite(value):
        return value <= float(LOSS_LEVEL)
    if type(value) is int or isinstance(value, Fraction):
        return value <= LOSS_LEVEL
    raise ValueError("Нет конечного изменения стоимости")


def tail(samples):
    if not samples:
        raise ValueError("Нет сценариев активного прогноза")
    return Tail(sum(loss_event(x) for x in samples), len(samples))


def warns(probability):
    return probability >= ALERT_LEVEL


def _decisions(samples):
    """Работает только с полями сигнала"""
    if samples is None:
        raise ValueError("Нет прогноза на активном сигнале")
    h, b, mix = (tail(samples[k]) for k in LAWS)
    if (h.total != b.total or mix.total != h.total + b.total
            or mix.count != h.count + b.count):
        raise ValueError("Несогласованная доля сценариев смеси")
    return {k: warns(v.probability) for k, v in zip(LAWS, (h, b, mix), strict=True)}


def alerts(rows):
    """Календарные счетчики, а решение на каждом сигнале предшествует факту"""
    counts = {k: dict.fromkeys(("hit", "miss", "false_alarm", "quiet"), 0) for k in LAWS}
    calendar = active = events = 0
    last_end = None
    for row in rows:
        day, end = row["day"], row["end"]
        if day >= end or (last_end is not None and day != last_end):
            raise ValueError("Нарушена связь календаря")
        last_end = end
        calendar += 1
        if not row["ready"]:
            continue
        entry = row["books"]["M"]
        decisions = _decisions(entry["samples"])
        actual = loss_event(entry["y"])
        active += 1
        events += actual
        for law, alarm in decisions.items():
            if actual:
                counts[law]["hit" if alarm else "miss"] += 1
            else:
                counts[law]["false_alarm" if alarm else "quiet"] += 1

    if not active:
        raise ValueError("Нет активных наблюдений")
    for result in counts.values():
        result["loss"] = MISS_COST * result["miss"] + result["false_alarm"]
    return {
        "calendar": calendar,
        "active": active,
        "events": events,
        "alerts": counts,
        "never": MISS_COST * events,
        "always": active - events,
    }
