"""Дополнительные номиналы и ценовой стресс фиксированного пакета"""

from math import fsum, isfinite

from r143.feed import FEE

CONTROLS = ("equal", "base")


def _debit(buy, sell, slip):
    return slip * fsum(((1 + FEE) * buy, (1 - FEE) * sell))


def stress(row, control, slip):
    """Списание задано в долях входящего счета, смещение в долях цены"""
    if control not in CONTROLS or not isfinite(slip) or slip < 0:
        raise ValueError("STRESS_INPUT")
    goals = row["goals"]
    extra_buy, extra_sell = [], []
    for c, h, z in zip(row["c"], goals["hist"], goals[control], strict=True):
        hist, reference = h - c, z - c
        extra_buy.append(max(0.0, max(0.0, hist) - max(0.0, reference)))
        extra_sell.append(max(0.0, max(0.0, -hist) - max(0.0, -reference)))
    buy, sell = fsum(extra_buy), fsum(extra_sell)
    debit = _debit(buy, sell, slip)
    return {
        "extra_buy": buy, "extra_sell": sell, "debit": debit,
        "factor": row["g"]["hist"] - debit,
    }
