"""Сигнал до исхода и точные проверки двух этапов покупки"""

from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r169 import feed as previous
from r169.feed import require, F, GRID, EPS, BUDGET, BOOKS, ZERO, ONE, q
from r134 import feed as archive

LAWS = ("H", "B")
STATES = ("PROP", "ALLOC", "STOP", "UNKNOWN")


def add(a, b):
    return tuple(x + y for x, y in zip(a, b, strict=True))


def risk(paths, y):
    """Потеря без комиссии при конкретном составе на входящих номиналах"""
    h, b = (tuple(previous.raw_loss(y, r) for r in paths[k]) for k in LAWS)
    return previous.risks(h, b)[0]["ROBUST"]


def partial(book, p):
    require(
        len(p) == len(book["d"])
        and all(0 <= v <= d for v, d in zip(p, book["d"], strict=True)),
        "Покупки",
    )
    y = add(book["h"], p)
    u = sum(p, ZERO)
    paid = (ONE + F) * u
    due = (ONE - F) * book["S"]
    cash = book["C"] - paid
    fee = F * (book["S"] + u)
    cap = ONE - fee
    require(cash + due + sum(y, ZERO) == cap, "Баланс")
    require(
        cap > 0 and 10 * max(y, default=ZERO) <= cap and 5 * sum(y, ZERO) <= 4 * cap,
        "Лимиты",
    )
    return dict(
        y=y,
        cash=cash,
        due=due,
        fee=fee,
        cap=cap,
        final_cash=cash + due - (ONE + F) * (book["P"] - u),
    )


def frame(c, e, z):
    require(
        len(z) == len(c) > 0 and min((*c, *z, e)) >= 0 and sum(c, ZERO) + e <= 1, "Доли"
    )
    h = tuple(min(x, v) for x, v in zip(c, z, strict=True))
    d = tuple(w - v for w, v in zip(z, h, strict=True))
    C = ONE - sum(c, ZERO) - e
    S = e + sum(c, ZERO) - sum(h, ZERO)
    P = sum(d, ZERO)
    U = min(P, C / (ONE + F))
    prop = tuple(x * U / P if P else ZERO for x in d)
    book = dict(c=c, e=e, z=z, h=h, d=d, C=C, S=S, P=P, U=U, prop=prop)
    final = partial(book, d)
    require(final["final_cash"] >= 0 and final["y"] == z, "Конечная касса")
    return book


def lower(book, paths, theta, w):
    """Нижняя оценка ES всех пакетов с платежом U по одному допустимому набору масс"""
    require(
        len(theta) == len(w) == 2 and sum(theta, ZERO) == 1 and min(theta) >= 0, "Смесь"
    )
    require(sum(sum(row, ZERO) for row in w) == 1, "Масса хвоста")
    a = [ZERO] * len(book["h"])
    for law, share, mass in zip(LAWS, theta, w, strict=True):
        mat = paths[law]
        require(
            len(mass) == len(mat) > 0
            and min(mass) >= 0
            and max(mass) * len(mat) <= 20 * share,
            "Доли хвоста",
        )
        for r, v in zip(mat, mass, strict=True):
            if v:
                a = [t - v * z for t, z in zip(a, r, strict=True)]
    left = book["U"]
    bound = F * (book["S"] + left) + sum(
        t * y for t, y in zip(a, book["h"], strict=True)
    )
    for t, d in sorted(zip(a, book["d"], strict=True)):
        take = min(d, left)
        bound += t * take
        left -= take
    require(left == 0, "Объем")
    return bound


def decide(book, paths, propose):
    p = book["prop"]
    step = partial(book, p)
    require(step["cash"] >= 0 and sum(p, ZERO) == book["U"], "Первая оплата")
    r = risk(paths, step["y"]) + step["fee"]
    book.update(prop_risk=r, chosen=None, status="UNKNOWN", witness=None)
    if r <= BUDGET:
        book.update(status="PROP", chosen=p)
        return
    require(book["U"] < book["P"], "Риск полной цели")
    if book["U"] == 0 or sum(d > 0 for d in book["d"]) == 1:
        book.update(status="STOP")
        return
    offer = propose(book, paths)
    if offer is None:
        return
    plan = tuple(map(Q, offer["p"]))
    require(sum(plan, ZERO) == book["U"], "Полный платеж")
    paid = partial(book, plan)
    require(paid["cash"] >= 0, "Касса предложения")
    val = risk(paths, paid["y"]) + paid["fee"]
    theta = tuple(map(Q, offer["theta"]))
    weights = tuple(tuple(map(Q, row)) for row in offer["w"])
    bound = lower(book, paths, theta, weights)
    require(bound <= val, "Двойственная оценка")
    book.update(witness=dict(p=plan, theta=theta, w=weights, upper=val, lower=bound))
    if val <= BUDGET:
        book.update(status="ALLOC", chosen=plan)
    elif bound > BUDGET:
        book.update(status="STOP")


def signal(src, propose):
    job = src["job"]
    require(
        len(set(job["keys"])) == len(job["keys"]) and max(job["dates"]) <= job["day"],
        "Состав и прошлое",
    )
    paths = {}
    for law, nodes in (("H", archive.historical(job)), ("B", src["nodes"])):
        mat = archive.scenarios(job, nodes)
        require(mat.shape == (len(job["history"]), len(job["keys"])), "Размерность")
        paths[law] = tuple(tuple(map(q, v)) for v in mat)
    books = {}
    for k in BOOKS:
        ref = previous.signal(k, src["books"][k], paths)
        scale = Q(ref["k"]["ROBUST"], GRID)
        z = tuple(scale * x for x in ref["x"])
        b = frame(ref["c"], ref["e"], z)
        final_risk = scale * ref["risk"]["ROBUST"] + F * (b["S"] + b["P"])
        require(final_risk <= BUDGET, "Конечный ES")
        b.update(target_risk=final_risk)
        decide(b, paths, propose)
        books[k] = b
    return paths, books


def walk(root, propose, *, with_close=False):
    days = archive.DAYS[: archive.DAYS.index(archive.STRICT_END) + 1]
    require(
        len(days) == 271
        and days[0] == "1996-12-31"
        and days[-1] == "2019-06-28"
        and q(archive.FEE) == F,
        "Границы",
    )
    tape = iter(archive.events(Path(root), through=days[-2], with_close=with_close))
    for day, end in zip(days[:-1], days[1:], strict=True):
        tag, src = next(tape)
        job = src["job"]
        require(tag == "signal" and (job["day"], job["end"]) == (day, end), "Сигнал")
        ready = bool(job["ready"])
        paths, books = signal(src, propose) if ready else ({}, {})
        row = dict(day=day, end=end, ready=ready, paths=paths, books=books)
        if with_close:
            tag, close = next(tape)
            require(
                tag == "close" and (close["day"], close["end"]) == (day, end),
                "Закрытие",
            )
            if ready:
                require(
                    all(x is not None and x >= -1 for x in close["actual"])
                    and len(close["actual"]) == len(job["keys"]),
                    "Исход",
                )
                row["actual"] = tuple(map(q, close["actual"]))
        yield row
    require(next(tape, None) is None, "Лишний период")


def panel(root, *, with_close=False):
    raw = (Path(root).parent / "r170" / "solutions.json").read_bytes()
    require(
        sha256(raw).hexdigest() == (HERE / "local.sha256").read_text().split()[0],
        "Версия предложений",
    )
    offers = iter(json.loads(raw))
    end = object()

    def replay(book, paths):
        v = next(offers, end)
        require(v is not end, "Не хватает предложений")
        return v

    rows = tuple(walk(root, replay, with_close=with_close))
    require(
        len(rows) == 270
        and sum(r["ready"] for r in rows) == 205
        and next(offers, end) is end,
        "Окно и предложения",
    )
    return rows
