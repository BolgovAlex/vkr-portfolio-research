"""Шлюз условной выдачи по известной части учебного счета"""

from fractions import Fraction
from pathlib import Path
import sys


_REVIEWS = str(Path(__file__).resolve().parents[3])
if _REVIEWS not in sys.path:
    sys.path.insert(0, _REVIEWS)

from r151 import feed


def _decision(status, signed=None):
    return dict(status=status, signed=signed)


def _check(row, arm, d, n=None):
    """Решение шлюза, причина и диагностические запасы для локальной команды"""
    if arm not in feed.ARMS:
        raise ValueError("Вариант должен быть K или J")
    if not isinstance(d, Fraction) or not 0 <= d <= 1:
        raise ValueError("Радиус")
    source = row["plans"][arm]
    if source["status"] not in ("FULL", "PARTIAL", "UNKNOWN"):
        return _decision("BLOCK"), ["SOURCE_" + source["status"]], None
    target = source["n"] if n is None else n
    size = len(row["z"])
    if not isinstance(target, (tuple, list)) or len(target) != size or any(
        type(q) is not int or q < 0 for q in target
    ):
        return _decision("BLOCK"), ["INVALID_TARGET"], None
    if row["C"] is None or any(value is None for value in row["frozen"]):
        return _decision("UNKNOWN"), ["UNKNOWN_FROZEN_VALUE"], None
    if row["e"] is None:
        return _decision("UNKNOWN"), ["UNKNOWN_EXIT_AMOUNT"], None
    if row["e"] and row.get("exit_confirmed", True) is not True:
        return _decision("UNKNOWN"), ["UNCONFIRMED_EXIT"], None
    if any(shares and z is None for shares, z in zip(target, row["z"], strict=True)):
        return _decision("BLOCK"), ["FROZEN_ORDER"], None

    signed = feed.signed(row, target)
    if (row["e"] or any(q is not None and q < 0 for q in signed)) and (
        row.get("proceeds_by_next_mark_confirmed", True) is not True
    ):
        return _decision("UNKNOWN"), ["UNCONFIRMED_PROCEEDS_DATE"], None
    if (row["C"] or any(row["m"]) or any(target)) and row.get("liquidation_assumed", True) is not True:
        return _decision("UNKNOWN"), ["UNCONFIRMED_LIQUIDATION"], None

    margins = feed.scores(row, target, d, short=True)
    failed = [key for key in feed.CHECKS if margins[key] < 0]
    if failed:
        return _decision("BLOCK"), failed, margins
    return _decision("CONDITIONAL" if any(signed) else "HOLD", signed), [], margins


def plan(row, arm, d, n=None):
    """Учебный допуск и подписанные изменения по всей исходной размерности"""
    return _check(row, arm, d, n)[0]
