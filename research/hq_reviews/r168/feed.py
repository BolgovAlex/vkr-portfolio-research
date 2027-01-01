"""Совместные распределения и факты для заданных позиций одного владельца"""

from math import fsum, isfinite
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as archive
from r152.feed import interval

BOOKS = ("M", "E", "H", "B")
LAWS = ("H", "B", "MIX")
EPS = 1e-10
DAYS = archive.DAYS[: archive.DAYS.index(archive.STRICT_END) + 1]


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def laws(hist, boost):
    h, b = tuple(sorted(hist)), tuple(sorted(boost))
    require(
        len(h) > 0 and len(h) == len(b) and all(isfinite(x) and x > -1 for x in h + b),
        "Сценарии",
    )
    return dict(H=h, B=b, MIX=tuple(sorted(h + b)))


def crps(values, y):
    """Равные вероятности с сохранением повторов"""
    v = sorted(values)
    n = len(v)
    require(n > 0 and isfinite(y) and all(map(isfinite, v)), "Значения распределения")
    return fsum(abs(x - y) for x in v) / n - fsum(
        (2 * i + 1 - n) * x for i, x in enumerate(v)
    ) / (n * n)


def change(x, ret, fee):
    require(
        len(x) == len(ret)
        and all(r is not None and isfinite(r) and r >= -1 for r in ret),
        "Изменения бумаг",
    )
    v = fsum(w * float(r) for w, r in zip(x, ret, strict=True)) - fee
    require(isfinite(v) and v > -1, "Стоимость счета")
    return v


def signal(src):
    job = src["job"]
    ready = bool(job["ready"])
    n = len(job["keys"])
    require(
        (8 <= n <= 16 if ready else n == 0) and n == len(set(job["keys"])), "Состав"
    )
    if ready:
        require(all(d <= job["day"] for d in job["dates"]), "Сведения после сигнала")
        h = archive.scenarios(job, archive.historical(job))
        b = archive.scenarios(job, src["nodes"])
        require(h.shape == b.shape == (len(job["history"]), n), "Совместные строки")
    books = {}
    for k in BOOKS:
        item = src["books"][k]
        x = item["x"]
        fee = item["fee"]
        require(
            len(x) == n
            and fee >= 0
            and min(x, default=0) >= 0
            and max(x, default=0) <= 0.1 * (1 - fee) + EPS
            and fsum(x) <= 0.8 * (1 - fee) + EPS,
            "Цели и расходы",
        )
        samples = None
        if ready:
            samples = laws(
                (change(x, r, fee) for r in h), (change(x, r, fee) for r in b)
            )
        books[k] = dict(fee=fee, samples=samples)
    return dict(day=job["day"], end=job["end"], ready=ready, books=books)


def walk(root):
    require(
        len(DAYS) == 271
        and DAYS[0] == "1996-12-31"
        and DAYS[-1] == "2019-06-28"
        and archive.FEE == 0.0003,
        "Границы",
    )
    tape = iter(archive.events(Path(root), through=DAYS[-2], with_close=True))
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        tag, src = next(tape)
        require(
            tag == "signal" and (src["job"]["day"], src["job"]["end"]) == (day, end),
            "Сигнал",
        )
        row = signal(src)
        tag, closed = next(tape)
        require(
            tag == "close" and (closed["day"], closed["end"]) == (day, end), "Закрытие"
        )
        for k, entry in row["books"].items():
            y = change(src["books"][k]["x"], closed["actual"], entry["fee"])
            account = closed["books"][k]
            require(
                account["missing_weight"] == 0
                and abs(account["multiplier"] - 1 - y) <= EPS,
                "Стоимость на закрытии",
            )
            entry["y"] = y
        yield row
    require(next(tape, None) is None, "Лишний период")


def panel(root):
    rows = tuple(walk(root))
    require(len(rows) == 270 and sum(r["ready"] for r in rows) == 205, "Окно")
    return rows
