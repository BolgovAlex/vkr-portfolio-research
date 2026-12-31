"""Арифметический размер целой позиции для заданной цели R131"""

from decimal import Decimal
from fractions import Fraction

from r130.results.sol_2.api import budget
from r131 import feed

ZERO = Fraction(0)
FEE = Fraction(str(feed.FEE))
NEXT_CLOSE = dict(zip(feed.DAYS, feed.CALENDAR[1:], strict=True))


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, Fraction)):
        raise ValueError(f"{label}: нужно конечное число")
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        raise ValueError(f"{label}: нужно конечное число") from None


def target_weights(job, signal, x):
    if not isinstance(job, dict) or not isinstance(signal, dict):
        raise ValueError("Нужны задание и состав на сигнале")
    start = job.get("day")
    if (
        not isinstance(start, str) or start not in NEXT_CLOSE
        or signal.get("day") != start or job.get("end") != NEXT_CLOSE[start]
    ):
        raise ValueError("Задание должно соответствовать соседним закрытиям R131")

    keys = job.get("keys")
    members = signal.get("members")
    if (
        not isinstance(members, dict) or not isinstance(keys, (list, tuple))
        or any(not isinstance(key, str) or not key or key not in members for key in keys)
        or len(set(keys)) != len(keys)
        or not isinstance(x, (list, tuple)) or len(x) != len(keys)
    ):
        raise ValueError("Цели должны соответствовать уникальным ключам задания")
    targets = tuple(_number(value, "Цель") for value in x)
    if any(w < 0 for w in targets) or sum(targets, ZERO) > 1:
        raise ValueError("Доли целей должны быть неотрицательными и давать не более единицы")
    return dict.fromkeys(members, ZERO) | dict(zip(keys, targets, strict=True))


def size(job, signal, x, nav, frame):
    weights = target_weights(job, signal, x)
    amount = _number(nav, "Капитал")
    if amount <= 0:
        raise ValueError("Капитал должен быть положительным")
    if not isinstance(frame, dict) or (frame.get("start"), frame.get("day")) != (job["day"], job["end"]):
        raise ValueError("Кадр назначения должен совпадать с границами задания")

    result = budget(signal, weights, frame, amount)
    buy_fee = result["whole"] * FEE
    return {
        **result,
        "buy_fee": buy_fee,
        "reserve": result["cash"] + result["rounding"] - buy_fee,
    }
