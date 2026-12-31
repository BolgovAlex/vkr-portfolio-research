"""Точный ценовой запас целого пакета при недопродаже до одной акции"""

from fractions import Fraction as Q
from typing import NamedTuple


ZERO = Q(0)
MAX_BP = Q(100)
BP = 10000


class Constraint(NamedTuple):
    name: str
    margin: Q
    erosion: Q


def _constraints(row, arm, n=None):
    from r150 import feed

    if arm not in feed.ARMS:
        raise ValueError("Ожидается K или J")
    plan = row["plans"][arm]
    if plan["status"] not in feed.USABLE:
        return None

    n = plan["n"] if n is None else n
    marked = feed.mark(row, n)
    held = feed.mark(row, row["m"])
    changes = tuple(b - a for a, b in zip(held, marked, strict=True))
    purchases = sum((change for change in changes if change > 0), ZERO)
    sales = -sum((change for change in changes if change < 0), ZERO)
    missed = tuple(
        z if change < 0 else ZERO for z, change in zip(row["z"], changes, strict=True)
    )
    f = feed.F
    cash_erosion = (1 + f) * purchases

    def net_erosion(miss):
        return cash_erosion + (1 - f) * (sales - miss)

    base = feed.scores(row, n, short=True)
    common_erosion = net_erosion(sum(missed, ZERO))
    lines = [
        Constraint("free", base["free"], cash_erosion),
        Constraint("due", base["due"], common_erosion),
        Constraint("remaining", base["remaining"], common_erosion),
        Constraint("stocks", base["stocks"], Q(4, 5) * common_erosion),
    ]
    # У каждого выпуска своя худшая комбинация и своя скорость потери запаса
    net = 1 - f * (row["e"] + sales + purchases)
    issuers = [
        Constraint("issuer", (net + f * d) / 10 - q - d, net_erosion(d) / 10)
        for q, d in zip(marked, missed, strict=True)
    ]
    if not issuers:
        issuers.append(Constraint("issuer", net / 10, net_erosion(ZERO) / 10))
    if min(line.margin for line in issuers) != base["issuer"]:
        raise ValueError("Начальный запас отдельного выпуска")
    return (*lines, *issuers), sales > 0


def _failed(lines, bp):
    from r150 import feed

    relative = Q(bp) / BP
    failed = {line.name for line in lines if line.margin < relative * line.erosion}
    return tuple(name for name in feed.CHECKS if name in failed)


def _buffer(lines):
    if any(line.margin < 0 for line in lines):
        return dict(status="STOP", bp=None)
    bp = min([MAX_BP, *(BP * line.margin / line.erosion for line in lines if line.erosion > 0)])
    return dict(status="CAPPED" if bp == MAX_BP else "BOUND", bp=bp)


def buffer(row, arm, n=None):
    """Допустимый максимум в б.п. при неизменных целых заявках"""
    result = _constraints(row, arm, n)
    return None if result is None else _buffer(result[0])
