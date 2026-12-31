"""Сравнение двух сохраненных структур Келли с одного состояния до сделки"""

import sys
from pathlib import Path
from math import fsum, isfinite, log, log1p
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as previous
from r132.feed import fixed

FEE = previous.FEE
EPS = 1e-10
DELTA = log1p(0.005) / 12
ARMS = ("H", "B", "M")
DAYS = previous.DAYS[: previous.DAYS.index(previous.STRICT_END) + 1]


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def gain(point, changes):
    x = point["x"]
    require(
        len(x) == len(changes)
        and all(t is not None and isfinite(t) and t >= -1 for t in changes),
        "Исход",
    )
    g = fsum((point["A"], *(v * t for v, t in zip(x, changes, strict=True))))
    require(isfinite(g) and g > 0, "Множитель")
    return g


def gap(points, changes):
    return log(gain(points["B"], changes)) - log(gain(points["H"], changes))


def expected(points, scenarios):
    require(len(scenarios) > 0, "Нет сценариев")
    return fsum(gap(points, changes) for changes in scenarios) / len(scenarios)


def choose(prediction):
    require(isfinite(prediction), "Прогноз")
    return "B" if prediction > EPS else "H"


def signal(row, positions):
    job = row["job"]
    books = row["books"]
    c, e = previous.align(job, positions)
    original = books["M"]
    require(
        abs(e - original["e"]) <= EPS
        and all(abs(x - y) <= EPS for x, y in zip(c, original["c"], strict=True)),
        "Состояние M",
    )
    points = {a: fixed(job, books[a], positions) for a in ARMS}
    for p in points.values():
        require(
            0 < p["A"] <= 1
            and max(p["x"], default=0) <= 0.1 * p["A"] + EPS
            and fsum(p["x"]) <= 0.8 * p["A"] + EPS,
            "Потолки",
        )
        require(abs(p["cost"] - FEE * p["turnover"]) <= EPS, "Ставка")
    require(
        all(
            abs(x - y) <= EPS
            for x, y in zip(points["M"]["x"], original["x"], strict=True)
        )
        and abs(original["fee"] - points["M"]["cost"]) <= EPS,
        "Перенос M",
    )
    cost = log(points["B"]["A"]) - log(points["H"]["A"])
    predictions = {"fee": cost}
    if job["ready"]:
        for name, nodes in (("H", previous.historical(job)), ("B", row["nodes"])):
            paths = previous.scenarios(job, nodes)
            require(
                paths.ndim == 2
                and paths.shape[1] == len(c)
                and np.isfinite(paths).all(),
                "Сценарии",
            )
            predictions[name] = expected(points, paths)
    else:
        require(not c and row["nodes"] is None and abs(cost) <= EPS, "Денежный месяц")
        predictions.update(H=0.0, B=0.0)
    predictions["mix"] = fsum((predictions["H"], predictions["B"])) / 2
    choices = {k: choose(v) for k, v in predictions.items()}
    return dict(
        day=job["day"],
        end=job["end"],
        ready=job["ready"],
        c=c,
        e=e,
        points=points,
        pred=predictions,
        choice=choices,
    )


def walk(root):
    events = previous.events(root, with_close=True, through=DAYS[-2])
    positions = {}
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, row = next(events)
        require(
            kind == "signal" and (row["job"]["day"], row["job"]["end"]) == (day, end),
            "Сигнал",
        )
        decision = signal(row, positions)
        kind, closed = next(events)
        require(
            kind == "close" and (closed["day"], closed["end"]) == (day, end), "Закрытие"
        )
        actual = tuple(closed["actual"])
        g = {a: gain(p, actual) for a, p in decision["points"].items()}
        gm = closed["books"]["M"]["multiplier"]
        require(abs(g["M"] - gm) <= EPS, "Исходный счет M")
        # Следующий вход всегда из сохраненной M, никакого переноса выбранной структуры
        positions = {
            key: v * (1 + r) / gm
            for key, v, r in zip(
                row["job"]["keys"], row["books"]["M"]["x"], actual, strict=True
            )
        }
        yield dict(**decision, r=actual, g=g, d=log(g["B"]) - log(g["H"]))
    require(next(events, None) is None, "Правая граница")
