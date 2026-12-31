"""Класс допуска покупок для подготовленного смешанного пакета"""

from r140 import feed


class Invalid(ValueError):
    """Причина остановки без параметров счета"""


def choose(t, mode):
    remaining = feed.greedy(t, mode)
    if not feed.permit(t, remaining, mode):
        raise Invalid("GREEDY_REFUSED")
    count = sum(remaining)
    if remaining == t["amounts"]:
        phase = "NOW"
    else:
        phase = "PARTIAL" if count else "FULL"
    return dict(phase=phase, max_count=count), remaining


def classify(t, mode):
    result, _ = choose(t, mode)
    return result
