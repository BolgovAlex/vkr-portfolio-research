"""Учебный перевод при ограничении просадки на одном вымышленном пути"""

import argparse
from fractions import Fraction as Q
from pathlib import Path
import sys
from typing import NamedTuple

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CENTS, transfer


LIMIT = Q(1, 4)
VOLATILE = (Q(1), Q(3, 2), Q(17, 16), Q(5, 4)) + (Q(3, 2),) * 9
SMOOTH = (Q(1), Q(9, 8), Q(5, 4), Q(11, 8)) + (Q(3, 2),) * 9


def scenario_cap(path):
    if not path or path[0] != 1 or any(
        not isinstance(value, (int, Q)) or value <= 0 for value in path
    ):
        raise ValueError("Путь начинается с единицы и содержит положительные точные отметки")
    peak = path[0]
    severity = 0
    for value in path[1:]:
        severity = max(severity, 1 + 3 * peak - 4 * value)
        peak = max(peak, value)
    return Q(1) if severity <= 1 else Q(1) / severity


def marks(path, amount):
    reserve = CENTS - amount
    return tuple(reserve + amount * value for value in path)


class Event(NamedTuple):
    peak_at: int
    trough_at: int
    recovery_at: int | None
    depth: Q


def drawdown(values):
    peak = worst_peak = trough = 0
    depth = Q(0)
    for month, value in enumerate(values[1:], 1):
        gap = Q(values[peak] - value, values[peak])
        if gap > depth:
            worst_peak, trough, depth = peak, month, gap
        if value > values[peak]:
            peak = month
    recovery = next(
        (i for i in range(trough + 1, len(values)) if values[i] >= values[worst_peak]), None
    ) if depth else 0
    return Event(worst_peak, trough, recovery, depth)


def display(value, places):
    return f"{value:,.{places}f}".replace(",", " ").replace(".", ",")


def usd(cents, places=2):
    return display(Q(cents, 100), places) + " USD"


def percent(fraction, places=10):
    return display(100 * fraction, places) + "%"


def verdict(depth):
    return "ЛИМИТ СОБЛЮДЕН" if depth <= LIMIT else "ПРЕВЫШЕНИЕ ЛИМИТА"


def demo():
    cap = scenario_cap(VOLATILE)
    amount, reserve = transfer(cap)
    values = marks(VOLATILE, amount)
    peak, trough, recovery, depth = drawdown(values)
    drop = values[peak] - values[trough]
    recovery_text = (
        f"месяц {recovery}, через {recovery - trough} месяца после дна"
        if recovery is not None else "UNKNOWN до конца сценария"
    )
    lines = [
        f"TEST - вымышленный счет {usd(CENTS)}",
        "Брокерское подключение отсутствует",
        f"Лимит просадки - {percent(LIMIT, 0)} от достигнутого пика",
        f"Максимальный перевод по сценарию - {usd(amount)} ({percent(cap, 2)})",
        f"Внешний денежный остаток - {usd(reserve)}",
        f"Месяц {peak} - пик {usd(values[peak])}",
        f"Месяц {trough} - дно {usd(values[trough])}",
        f"Падение - {usd(drop)} или {percent(depth, 2)} от пика | {verdict(depth)}",
        f"Восстановление пика - {recovery_text}",
    ]
    if amount < CENTS:
        raised = marks(VOLATILE, amount + 1)
        p, t, _, raised_depth = drawdown(raised)
        lines.append(
            f"Плюс один цент - перевод {usd(amount + 1)}, просадка "
            f"{usd(raised[p] - raised[t], 6)} или {percent(raised_depth)} | "
            f"{verdict(raised_depth)}"
        )

    full, _ = transfer(1)
    first, second = marks(VOLATILE, full), marks(SMOOTH, full)
    lines += [
        "",
        f"При полном переводе оба пути заканчиваются на {usd(first[-1])}",
        f"Путь с падением - просадка {percent(drawdown(first).depth, 6)}",
        f"Плавный путь - просадка {percent(drawdown(second).depth, 2)}",
    ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", required=True, help="показать пример TEST")
    parser.parse_args()
    print(demo())


if __name__ == "__main__":
    main()
