"""Известные целые заявки и интервалы стоимости замороженных позиций"""

from collections import deque
from fractions import Fraction as Q
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r132 import feed as archive
from r150 import feed as old

ARMS, BOOKS, DAYS = old.ARMS, old.BOOKS, old.DAYS
F, KEEP, require = old.F, old.KEEP, old.require
mark, scale = old.mark, old.scale
ZERO = Q(0)
PRIMARY = Q(1, 10)
RADII = (ZERO, PRIMARY, Q(1))
CHECKS = ("free", "due", "past", "current", "issuer", "stocks")


def prepare(src, prior):
    """Фиксировать целые заявки только по известным оценкам"""
    require(len(prior) == 11 and min(prior) > 0 and src["V"] > 0, "История капитала")
    past = KEEP * max(prior[1:]) / src["V"]
    require(
        src["due"] == KEEP * prior[0] / src["V"]
        and src["remaining"] == max(past, KEEP),
        "Начатые годовые сроки",
    )
    require(
        src["ready"]
        and sum(src["c"], ZERO) + src["e"] <= 1
        and min((*src["c"], src["e"])) >= 0,
        "Состояние",
    )
    row = {
        k: src[k]
        for k in ("book", "day", "V", "c", "e", "z", "due", "remaining", "reason")
    }
    row["past"] = past
    row["frozen"] = tuple(
        c if z is None else ZERO for c, z in zip(src["c"], src["z"], strict=True)
    )
    row["C"] = sum(row["frozen"], ZERO)
    row["m"] = tuple(
        c // z if z is not None else 0 for c, z in zip(src["c"], src["z"], strict=True)
    )
    row["free0"] = 1 - src["e"] - row["C"] - sum(mark(row, row["m"]), ZERO)
    require(
        row["free0"] >= 0
        and all(
            (v == w if z is not None else v == (None if c else 0))
            for v, w, c, z in zip(src["m"], row["m"], row["c"], row["z"], strict=True)
        ),
        "Начальные количества",
    )
    row["plans"] = {}
    for arm in ARMS:
        p = src["plans"][arm]
        require(
            p["status"] in (*old.USABLE, "UNKNOWN") and p["q"] is not None,
            "Исходный план",
        )
        n = tuple(
            x // z if z is not None else 0
            for x, z in zip(p["q"], src["z"], strict=True)
        )
        require(
            (row["C"] > 0) == (p["status"] == "UNKNOWN")
            and (row["C"] > 0 or n == p["n"]),
            "Покрытие R150",
        )
        row["plans"][arm] = dict(status=p["status"], q=p["q"], n=n)
    return row


def signed(row, n):
    """Нет заявки по бумаге без цены, включая недоступную новую покупку"""
    mark(row, n)
    return tuple(
        b - a if z is not None else None
        for a, b, z in zip(row["m"], n, row["z"], strict=True)
    )


def scores(row, n, d=PRIMARY, *, short=True):
    """Точные минимумы на диапазоне оценок и исполнений в долях опорного капитала"""
    require(isinstance(d, Q) and 0 <= d <= 1, "Радиус")
    q = mark(row, n)
    held = mark(row, row["m"])
    buys = sum((max(ZERO, y - x) for x, y in zip(held, q, strict=True)), ZERO)
    sales = sum((max(ZERO, x - y) for x, y in zip(held, q, strict=True)), ZERO)
    fee = F * (row["e"] + sales + buys)
    free = row["free0"] - (1 + F) * buys
    extra = tuple(
        z if short and m > v else ZERO
        for z, m, v in zip(row["z"], row["m"], n, strict=True)
    )
    missed = sum(extra, ZERO)
    cash = free + (1 - F) * (row["e"] + sales - missed)
    known = sum(q, ZERO) + missed
    largest = max((x + y for x, y in zip(q, extra, strict=True)), default=ZERO)
    C = row["C"]
    top = max(row["frozen"], default=ZERO)
    low, high = 1 - d * C, 1 + d * C
    small = known + (1 - d) * C
    big = known + (1 + d) * C
    r_low = KEEP * (small - max(largest, (1 - d) * top))
    r_high = KEEP * (big - max(largest, (1 + d) * top))
    issuer = min(
        (
            (low - fee + F * l) / 10 - x - l
            for x, l, z in zip(q, extra, row["z"], strict=True)
            if z is not None
        ),
        default=(low - fee) / 10,
    )
    if C > 0:
        issuer = min(issuer, (low + 2 * d * top - fee) / 10 - (1 + d) * top)
    return dict(
        free=free,
        due=cash + r_low - row["due"],
        past=cash + (1 - F) * r_low - row["past"],
        current=cash + (1 - F) * r_high - KEEP * high,
        issuer=issuer,
        stocks=4 * (high - fee + F * missed) / 5 - big,
    )


def walk(root):
    """Сохраненные состояния и десять прежних стартов второго срока"""
    first = archive.DAYS.index(DAYS[0])
    history = {b: deque(maxlen=11) for b in BOOKS}
    for _, orders, _ in archive.records(
        root, first=archive.DAYS[first - 11], through=old.ANCHOR
    ):
        for b in BOOKS:
            history[b].append(Q(str(orders[b]["nav"])))
    for src in old.walk(root):
        h = history[src["book"]]
        row = prepare(src, tuple(h))
        h.append(src["V"])
        yield row
