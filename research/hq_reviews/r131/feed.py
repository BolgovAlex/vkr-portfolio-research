"""Единые входы R131. Оценка следующего месяца всегда запрашивается отдельно"""

import gzip
import json
import math
import sys
from hashlib import sha256
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r130 import feed as old
from r130.results.astra import api as base

DAYS, CALENDAR, END = old.DAYS, old.CALENDAR, old.END
FIRST, LAST = DAYS[0], DAYS[-1]
LEVELS = (0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95, 0.99)
FIELDS = old.BFIELDS
FEE = 0.0003
sessions = old.sessions


def finite(y):
    if type(y) not in (int, float) or not math.isfinite(y) or y < -1:
        raise ValueError("Недопустимое изменение")
    return float(y)


def prior(root):
    return Path(root).parent / "r130"


def check_job(j, day):
    k = j["keys"]
    if (
        j["day"] != day
        or len(set(k)) != len(k)
        or j["ready"] != (j["size"] >= 8 and j["good"] >= 36)
        or not set(j["links"]) <= set(k)
        or len(set(j["links"].values())) != len(j["links"])
    ):
        raise ValueError((day, "Некорректный состав"))
    if not j["ready"]:
        if k or j["history"] or j["dates"] or j["features"]:
            raise ValueError((day, "Лишние бумаги"))
        return
    if not (
        8 <= len(k) == j["size"] <= 16
        and 36 <= len(j["dates"]) == len(j["history"]) == j["common"] <= 60
        and j["dates"] == sorted(set(j["dates"]))
        and set(j["dates"]) <= set(old.dates_for(day))
        and np.shape(j["history"]) == (j["common"], len(k))
        and np.shape(j["features"]) == (len(k), 4)
        and np.isfinite(j["features"]).all()
        and (np.asarray(j["features"])[:, 1] > 0).all()
    ):
        raise ValueError((day, "Некорректное окно"))
    for row in j["history"]:
        for y in row:
            finite(y)


def jobs(root, *, first=FIRST, through=LAST):
    if first not in DAYS or through not in DAYS or first > through:
        raise ValueError("Интервал сигналов")
    file = Path(root) / "jobs.gz"
    if (
        sha256(file.read_bytes()).hexdigest()
        != (HERE / "local.sha256").read_text().split()[0]
    ):
        raise ValueError("Версия заданий")
    with gzip.open(file, "rt", encoding="utf-8") as f:
        last = None
        for line, day, end in zip(f, DAYS, CALENDAR[1:], strict=True):
            if day > through:
                break
            j = json.loads(line)
            check_job(j, day)
            if not set(j["links"].values()) <= set(last or ()):
                raise ValueError((day, "Предыдущая позиция"))
            last = tuple(j["keys"])
            if day >= first:
                yield dict(j, end=end, keys=last)


def school(root, *, first=FIRST, through=LAST):
    cache = {}
    for job, (s, h) in zip(
        jobs(root, first=first, through=through),
        old.windows(prior(root), first=first, through=through),
        strict=True,
    ):
        if job["day"] != s["day"]:
            raise ValueError("Сдвиг состава")
        base.calendar(s, h)
        for t in cache.keys() - {p["day"] for p in h}:
            del cache[t]
        for p in h:
            d = p["day"]
            if d in cache:
                continue
            rows = p["rows"]
            candidates = base.screen(rows, "features")[0]
            kept = [
                rows[k] for k in sorted(candidates) if old.usable(p, rows[k], "EARLY")
            ]
            if len(kept) < 60:
                cache[d] = None
                continue
            field = "early_s03" if d < "1995-02-01" else "snapshot"
            y = tuple(finite(r[field]) for r in kept)
            x = tuple(tuple(r["features"][name] for name in FIELDS) for r in kept)
            cache[d] = {"day": d, "x": x, "y": y}
        blocks = tuple(cache[p["day"]] for p in h if cache[p["day"]] is not None)
        if len(blocks) != job["good"]:
            raise ValueError("Состав прошлого")
        yield job, blocks if job["ready"] else ()


def historical(job):
    """Девять исторических узлов каждой бумаги, уровень по столбцам"""
    a = np.asarray(job["history"], dtype=float)
    if a.ndim != 2 or len(a) == 0 or not np.isfinite(a).all() or a.min() < -1:
        raise ValueError("Исторический ряд")
    cut = [(i * len(a) + 99) // 100 - 1 for i in (1, 5, 10, 25, 50, 75, 90, 95, 99)]
    return np.sort(a, axis=0)[cut, :].T.copy()


def scenarios(job, nodes):
    a = np.asarray(job["history"], dtype=float)
    b = np.asarray(nodes, dtype=float)
    if (
        a.ndim != 2
        or not a.size
        or b.shape != (a.shape[1], len(LEVELS))
        or not np.isfinite(a).all()
        or a.min() < -1
        or not np.isfinite(b).all()
    ):
        raise ValueError("Матрица сценариев")
    ans = np.empty_like(a)
    for i, column in enumerate(a.T):
        values = np.sort(column)
        u = (
            np.searchsorted(values, column, "left")
            + np.searchsorted(values, column, "right")
        ) / (2 * len(values))
        q = np.sort(b[i])
        knots = [min(values[0], q[0]), *q, max(values[-1], q[-1])]
        ans[:, i] = np.interp(u, (0.0, *LEVELS, 1.0), knots)
    if not np.isfinite(ans).all():
        raise ValueError("Нечисловой сценарий")
    return np.maximum(ans, -1.0)


def equal(n, c, e):
    if not (
        len(c) == n
        and 0 <= n <= 16
        and all(math.isfinite(x) and x >= 0 for x in (*c, e))
        and sum(c) + e <= 1 + 1e-10
    ):
        raise ValueError("Предыдущие доли")
    if n == 0:
        return ()
    if n < 8:
        raise ValueError("Малая корзина")
    a = 1.0
    for _ in range(10):
        w = 0.8 * a / n
        a = 1 - FEE * (e + sum(abs(w - v) for v in c))
    return (0.8 * a / n,) * n


def outcomes(root, **options):
    yield from old.outcomes(prior(root), **options)


def actual(job, outcome):
    if job["day"] != outcome["start"] or job["end"] != outcome["day"]:
        raise ValueError("Границы оценки")
    field = "snapshot" if job["end"] <= "2021-10-29" else "s02"
    v = [outcome["rows"][k]["values"][field] for k in job["keys"]]
    return tuple(None if y is None else finite(y) for y in v)


def signals(root, **options):
    yield from old.signals(prior(root), **options)


def accounts(root, **options):
    yield from old.accounts(prior(root), **options)
