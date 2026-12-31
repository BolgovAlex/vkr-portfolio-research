"""Единый вход по прежним долям. Итоги включают только строгую историю"""

from math import fsum, isfinite, prod
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as old

BOOKS = old.BOOKS
N = old.DAYS.index(old.STRICT_END)
YEAR = 12
LIMIT = 0.25
PAIRS = (("H", "M"), ("B", "H"), ("B", "M"))


def annual(g):
    if len(g) < YEAR or any(not isfinite(x) or x <= 0 for x in g):
        raise ValueError("Нет полных положительных множителей за год")
    values = tuple(prod(g[i : i + YEAR]) for i in range(len(g) - YEAR + 1))
    if any(not isfinite(x) or x <= 0 for x in values):
        raise ValueError("Не определена стоимость через год")
    return tuple(1 - x for x in values)


def tail(loss):
    """Эмпирическая квантиль и нормированные веса 5% худших окон"""
    n = len(loss)
    if not n or not all(isfinite(x) for x in loss):
        raise ValueError("Требуется непустой конечный ряд")
    q = sorted(loss, reverse=True)[n // 20]
    worse = sum(x > q for x in loss)
    tied = sum(x == q for x in loss)
    edge = (n - 20 * worse) / (n * tied)
    weights = tuple(20 / n if x > q else edge if x == q else 0.0 for x in loss)
    return q, weights


def average(x, w):
    return fsum(a * b for a, b in zip(x, w, strict=True))


def assemble(rows):
    series = {k: {field: [] for field in ("g", "fee", "turnover")} for k in BOOKS}
    ready = []
    rows = iter(rows)
    for i, day in enumerate(old.DAYS[:N]):
        kind, signal = next(rows)
        event, close = next(rows)
        job = signal["job"]
        if (
            kind != "signal"
            or event != "close"
            or day != job["day"]
            or close["day"] != day
            or close["end"] != old.DAYS[i + 1]
            or close["end"] != job["end"]
        ):
            raise ValueError("Нарушена пара сигнал и закрытие")
        ready.append(bool(job["ready"]))
        for key, b in series.items():
            src = signal["books"][key]
            end = close["books"][key]
            if end["missing_weight"] != 0:
                raise ValueError("Подстановка по положительной позиции")
            b["g"].append(end["multiplier"])
            b["fee"].append(src["fee"])
            b["turnover"].append(src["turnover"])
    if next(rows, None) is not None or len(ready) != 270:
        raise ValueError("Неверная граница истории")
    for b in series.values():
        for name, x in b.items():
            b[name] = tuple(x)
        b["loss"] = annual(b["g"])
    return dict(
        books=series,
        ready=tuple(ready),
        scope=dict(
            months=N,
            excluded=len(old.DAYS) - N,
            windows=N - YEAR + 1,
            calendar=N // YEAR,
            ready=sum(ready),
        ),
    )


def panel(root):
    return assemble(old.events(root, with_close=True, through=old.DAYS[N - 1]))
