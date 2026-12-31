"""Допустимая часть исходного плана при защите всех годовых стартов"""

from fractions import Fraction as Q
from math import fsum, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as previous

BOOKS = ("H", "B", "M")
DAYS = previous.DAYS[: previous.DAYS.index(previous.STRICT_END) + 1]
KEEP = Q(3, 4)
ZERO = Q(0)
ONE = Q(1)
EPS = 1e-10


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def ratios(values):
    return tuple(Q(str(v)) for v in values)


def floor(history):
    require(1 <= len(history) <= 12 and min(history) > 0, "История капитала")
    return KEEP * max(history) / history[-1]


def point(row, scale, fee_bp=3, slip_bp=0):
    require(isinstance(scale, Q) and 0 <= scale <= 1, "Доля плана")
    require(
        type(fee_bp) is int
        and type(slip_bp) is int
        and 0 <= fee_bp <= 100
        and 0 <= slip_bp <= 100,
        "Расходы",
    )
    t, s = Q(fee_bp, 10000), Q(slip_bp, 10000)
    moves = [scale * v - c for v, c in zip(row["x"], row["c"], strict=True)]
    buy = sum((d for d in moves if d > 0), ZERO)
    sell = row["e"] + sum((-d for d in moves if d < 0), ZERO)
    stock = scale * sum(row["x"], ZERO)
    cost = t * ((1 + s) * buy + (1 - s) * sell) + s * (buy + sell)
    a = 1 - cost
    return dict(
        scale=scale,
        buys=buy,
        sells=sell,
        stock=stock,
        cost=cost,
        A=a,
        cash=a - stock,
        name_slack=a / 10 - scale * max(row["x"], default=ZERO),
        stock_slack=4 * a / 5 - stock,
    )


def protect(row, target, fee_bp=3, slip_bp=0):
    """Точная верхняя граница на отрезке пропорционального сокращения"""
    require(isinstance(target, Q) and target >= 0, "Денежная граница")

    def at(lam):
        p = point(row, lam, fee_bp, slip_bp)
        return p, (p["cash"] - target, p["name_slack"], p["stock_slack"])

    right, g = at(ONE)
    if min(g) >= 0:
        return dict(status="FULL", plan=right)
    left, h = at(ZERO)
    if min(h) < 0:
        return dict(status="STOP", plan=None)
    # Допустимое множество содержит ноль и является интервалом
    breaks = sorted(
        {c / v for v, c in zip(row["x"], row["c"], strict=True) if 0 < c < v}
    )
    lo, hi = 0, len(breaks)
    while lo < hi:
        mid = (lo + hi) // 2
        p, m = at(breaks[mid])
        if min(m) >= 0:
            left, h = p, m
            lo = mid + 1
        else:
            right, g = p, m
            hi = mid
    fraction = min(v / (v - w) for v, w in zip(h, g, strict=True) if w < 0)
    solution, m = at(left["scale"] + fraction * (right["scale"] - left["scale"]))
    require(min(m) == 0 and solution["scale"] < ONE, "Неточное касание")
    return dict(status="CUT", plan=solution)


def decisions(signal, histories):
    out = []
    job = signal["job"]
    for book in BOOKS:
        src = signal["books"][book]
        nav = Q(str(src["nav"]))
        h = histories[book]
        if not h:
            require(nav == 100000, "Начальный капитал")
        h.append(nav)
        del h[:-12]
        c, x = ratios(src["c"]), ratios(src["x"])
        e = Q(str(src["e"]))
        require(min((e, *c, *x)) >= 0 and sum(c, ZERO) + e <= 1, "Позиции")
        row = dict(
            book=book,
            day=job["day"],
            end=job["end"],
            ready=job["ready"],
            history=tuple(h),
            c=c,
            e=e,
            x=x,
            D=floor(h),
        )
        raw = point(row, ONE)
        require(
            abs(float(raw["cost"]) - src["fee"]) <= EPS
            and min(raw["name_slack"], raw["stock_slack"]) >= -EPS,
            "Исходный план",
        )
        out.append(
            dict(**row, raw=raw, guard=protect(row, row["D"]), flat=protect(row, KEEP))
        )
    return out


def growth(point0, row):
    result = fsum(
        (
            float(point0["A"]),
            *(
                float(point0["scale"] * x) * r
                for x, r in zip(row["x"], row["r"], strict=True)
            ),
        )
    )
    require(result > 0 and isfinite(result), "Множитель")
    return result


def walk(root):
    stream = previous.events(root, with_close=True, through=DAYS[-2])
    histories = {b: [] for b in BOOKS}
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, signal = next(stream)
        require(
            kind == "signal"
            and (signal["job"]["day"], signal["job"]["end"]) == (day, end),
            "Сигнал",
        )
        pending = decisions(signal, histories)
        kind, close = next(stream)
        require(
            kind == "close" and (close["day"], close["end"]) == (day, end), "Закрытие"
        )
        r = tuple(close["actual"])
        require(
            all(v is not None and isfinite(v) and v >= -1 for v in r), "Изменение цены"
        )
        for p in pending:
            g = close["books"][p["book"]]["multiplier"]
            row = dict(**p, r=r, g=g)
            require(abs(growth(p["raw"], row) - g) <= EPS, "Архивная оценка")
            yield row
    require(next(stream, None) is None, "Граница")


def scope(rows):
    return {
        book: {
            key: sum(r["guard"]["status"] == key for r in rows if r["book"] == book)
            for key in ("FULL", "CUT", "STOP")
        }
        for book in BOOKS
    }
