"""Сравнение готовых составов на одну сумму до открытия следующего исхода"""

from fractions import Fraction as Q
from math import fsum, isfinite, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as archive
from r152.feed import interval, DELTA
from r169.feed import ZERO, ONE, BUDGET, BOOKS, q, raw_loss, risks, require

PAIRS = ("BH", "BM", "HM")
LAWS = ("H", "B")
F = Q(1, 1000)
EPS = 1e-10
DAYS = archive.DAYS[: archive.DAYS.index(archive.STRICT_END) + 1]


def composition(x, paths):
    require(len(x) > 0 and min(x) >= 0, "Состав")
    s = sum(x, ZERO)
    w = tuple(v / s for v in x) if s else x
    losses = {law: tuple(raw_loss(w, r) for r in paths[law]) for law in LAWS}
    rho = risks(losses["H"], losses["B"])[0]["ROBUST"]
    bounds = {
        "size": s,
        "equity": Q(4, 5) / (ONE + Q(4, 5) * F),
        "name": ONE / (10 * max(w) + F),
    }
    if rho + F > ZERO:
        bounds["es"] = BUDGET / (rho + F)
    return dict(
        s=s, w=w, losses=losses, rho=rho, bounds=bounds, limit=min(bounds.values())
    )


def spread(left, right):
    require(left > ZERO and right > ZERO, "Неположительная стоимость")
    return log1p(float((left - right) / right))


def matched(a, b):
    amount = min(a["limit"], b["limit"])
    fee = F * amount
    cap = ONE - fee
    cash = cap - amount
    vs = tuple(tuple(amount * x for x in side["w"]) for side in (a, b))
    es = tuple(amount * side["rho"] + fee for side in (a, b))
    require(
        cash >= ZERO and 5 * amount <= 4 * cap and max(es) <= BUDGET, "Касса и риск"
    )
    require(
        all(sum(v, ZERO) == amount and 10 * max(v) <= cap for v in vs),
        "Суммы и лимит выпуска",
    )
    require(len(vs[0]) == len(vs[1]), "Общий состав")
    pred = {}
    for law in LAWS:
        values = tuple(
            spread(cap - amount * x, cap - amount * y)
            for x, y in zip(a["losses"][law], b["losses"][law], strict=True)
        )
        pred[law] = fsum(values) / len(values)
    return dict(amount=amount, fee=fee, cash=cash, v=vs, es=es, pred=pred)


def signal(src):
    job = src["job"]
    require(
        len(set(job["keys"])) == len(job["keys"]) and max(job["dates"]) <= job["day"],
        "История",
    )
    paths = {}
    for law, nodes in (("H", archive.historical(job)), ("B", src["nodes"])):
        mat = archive.scenarios(job, nodes)
        require(mat.shape == (len(job["history"]), len(job["keys"])), "Размерность")
        paths[law] = tuple(tuple(map(q, v)) for v in mat)
    books = {k: composition(tuple(map(q, src["books"][k]["x"])), paths) for k in BOOKS}
    plans = {k: matched(books[k[0]], books[k[1]]) for k in PAIRS}
    return books, plans


def outcome(plan, r):
    def terminal(v):
        require(len(r) == len(v), "Длина исхода")
        change = ZERO
        for w, y in zip(v, r, strict=True):
            if w == ZERO:
                continue
            require(y is not None and y >= -1, "UNKNOWN - изменение позиции")
            change += w * y
        return ONE - plan["fee"] + change

    g = tuple(terminal(v) for v in plan["v"])
    return dict(g=g, d=spread(*g))


def empty():
    return dict(
        amount=ZERO,
        fee=ZERO,
        cash=ONE,
        v=((), ()),
        es=(ZERO, ZERO),
        pred=dict(H=0.0, B=0.0),
        g=(ONE, ONE),
        d=0.0,
    )


def panel(root):
    require(
        len(DAYS) == 271 and DAYS[0] == "1996-12-31" and DAYS[-1] == "2019-06-28",
        "Границы",
    )
    tape = iter(archive.events(Path(root), through=DAYS[-2], with_close=True))
    rows = []
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        tag, src = next(tape)
        job = src["job"]
        require(tag == "signal" and (job["day"], job["end"]) == (day, end), "Сигнал")
        ready = bool(job["ready"])
        books, plans = signal(src) if ready else ({}, {k: empty() for k in PAIRS})
        tag, close = next(tape)
        require(tag == "close" and (close["day"], close["end"]) == (day, end), "Исход")
        actual = ()
        if ready:
            actual = tuple(None if x is None else q(x) for x in close["actual"])
            for p in plans.values():
                p.update(outcome(p, actual))
        rows.append(
            dict(day=day, end=end, ready=ready, books=books, pairs=plans, actual=actual)
        )
    require(next(tape, None) is None and sum(r["ready"] for r in rows) == 205, "Окно")
    return tuple(rows)


def support(values):
    require(all(isfinite(float(x)) for x in values), "Нечисловое значение")
    return sum(abs(float(x)) > EPS for x in values)


def estimate(values, block=6):
    require(
        len(values) == 270
        and all(v is not None and isfinite(float(v)) for v in values),
        "Весь календарь",
    )
    stats = interval(values, block)
    if min(stats["support"]) < 5:
        return None
    return {key: round(10000 * stats[key], 6) for key in ("mean", "low", "high")}


def counts(rows, key):
    p = [r["pairs"][key] for r in rows]
    return dict(
        months=len(p),
        active=sum(r["ready"] for r in rows),
        invested=sum(x["amount"] > ZERO for x in p),
        wins=sum(x["g"][0] > x["g"][1] for x in p),
        losses=sum(x["g"][0] < x["g"][1] for x in p),
    )
