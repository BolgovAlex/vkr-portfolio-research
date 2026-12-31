"""Две фиксированные структуры при общей доле акций и одном исходном счете"""

from hashlib import sha256
import json
from math import fsum, isfinite
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r134 import feed as previous
from r152.feed import (
    DAYS,
    DELTA,
    EPS,
    FEE_BP,
    LAWS,
    block_indices,
    change,
    interval,
    loss,
    point,
    require,
)

SIZES = ("V", "E")
TOL = 1e-10
CAP = 0.1
TOTAL = 0.8


def history(job):
    """Совместные сценарии, известные при выборе V"""
    paths = previous.scenarios(job, previous.historical(job))
    require(
        paths.shape == (len(job["history"]), len(job["keys"]))
        and len(paths) > 0
        and np.isfinite(paths).all(),
        "Исторические сценарии",
    )
    z = paths - paths.mean(axis=0)
    return paths, z.T @ z / len(z)


def gap(cov, w):
    """Численная верхняя оценка возможного уменьшения сценарной дисперсии"""
    x = np.asarray(w, dtype=float)
    require(
        8 <= len(x) <= 16
        and cov.shape == (len(x), len(x))
        and np.isfinite(cov).all()
        and min(x) >= 0
        and max(x) <= CAP
        and abs(fsum(x) - TOTAL) <= 1e-12,
        "Допустимость V",
    )
    g = 2 * (cov @ x)
    return float(change(x, g) - CAP * fsum(sorted(g)[:8]))


def signal(src, v):
    job = src["job"]
    m = src["books"]["M"]
    c, e = m["c"], m["e"]
    n = len(c)
    ready = job["ready"]
    require(
        n == len(v) == len(job["keys"]) and (8 <= n <= 16 if ready else n == 0),
        "Размер корзины",
    )
    w = {"V": tuple(v), "E": (TOTAL / n,) * n if ready else ()}
    points = {k: point(c, e, w[k]) for k in SIZES}
    paths = {}
    error = None
    if ready:
        hist, cov = history(job)
        error = gap(cov, w["V"])
        require(-1e-12 <= error <= TOL, "Точность V")
        boosted = previous.scenarios(job, src["nodes"])
        require(
            boosted.shape == hist.shape and np.isfinite(boosted).all(), "Сценарии B"
        )
        paths = {"H": hist, "B": boosted}
    return dict(
        day=job["day"],
        end=job["end"],
        ready=ready,
        w=w,
        c=c,
        e=e,
        points=points,
        paths=paths,
        gap=error,
    )


def read_weights(root):
    data = (root / "weights.json").read_bytes()
    require(
        sha256(data).hexdigest() == (HERE / "local.sha256").read_text().split()[0],
        "Версия V",
    )
    rows = json.loads(data)
    require(len(rows) == 270 and sum(bool(r) for r in rows) == 205, "Окно V")
    return rows


def walk(root):
    root = Path(root)
    rows = read_weights(root)
    events = previous.events(root.parent / "r132", with_close=True, through=DAYS[-2])
    for day, end, v in zip(DAYS[:-1], DAYS[1:], rows, strict=True):
        kind, src = next(events)
        require(
            kind == "signal" and (src["job"]["day"], src["job"]["end"]) == (day, end),
            "Сигнал",
        )
        row = signal(src, v)
        kind, closed = next(events)
        require(
            kind == "close" and (closed["day"], closed["end"]) == (day, end), "Закрытие"
        )
        actual = tuple(closed["actual"])
        require(
            len(actual) == len(v)
            and all(t is not None and isfinite(t) and t >= -1 for t in actual),
            "Исход",
        )
        y = {k: change(row["w"][k], actual) for k in SIZES}
        require(all(isfinite(t) and t > -1 for t in y.values()), "Прирост")
        require(
            abs(
                (1 - src["books"]["E"]["fee"]) * (1 + y["E"])
                - closed["books"]["E"]["multiplier"]
            )
            <= EPS,
            "Сверка равных долей",
        )
        yield dict(**row, y=y)
    require(next(events, None) is None, "Граница окна")
