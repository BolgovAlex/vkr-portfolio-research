"""Внешние заявки двух архивных портфелей одного владельца"""

import sys
from fractions import Fraction as Q
from pathlib import Path

ZERO, ONE, HALF = Q(0), Q(1), Q(1, 2)
F = Q(3, 10000)
EPS = Q(1, 100000)
REL = Q(1, 10**10)
BOOKS = ("H", "B", "M")
PAIRS = ("HB", "HM", "BM")
GRID = (0, 25, 50, 75, 100)
MODES = ("SEPARATE", "POOL", "LOCK", "NET")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sides(d, exit_gross):
    return sum((x for x in d if x > 0), ZERO), sum((-x for x in d if x < 0), exit_gross)


def book(nav, c, x, e):
    """Доли c, x, e на одном и том же входящем капитале"""
    c, x = tuple(c), tuple(x)
    require(
        len(c) == len(x) and all(type(v) in (Q, int) for v in (nav, *c, *x, e)),
        "Точные входы книги",
    )
    nav = Q(nav)
    require(nav > 0 and min((*c, *x, e)) >= 0 and sum(c, ZERO) + e <= 1, "Остатки")
    old = tuple(nav * v for v in c)
    target = tuple(nav * v for v in x)
    d = tuple(w - v for w, v in zip(target, old, strict=True))
    E = nav * e
    P, S = sides(d, E)
    C = nav - sum(old, ZERO) - E
    cap = nav - F * (P + S)
    require(
        cap > 0
        and max(target, default=ZERO) <= cap / 10 + REL * nav
        and sum(target, ZERO) <= 4 * cap / 5 + REL * nav,
        "Доли после комиссии",
    )
    require(C + (1 - F) * S - (1 + F) * P == cap - sum(target, ZERO), "Баланс")
    return dict(nav=nav, old=old, target=target, d=d, E=E, C=C, P=P, S=S)


def merge(a, b, alpha=HALF, saved=ZERO):
    """Один сигнал. saved - только доступная экономия прошлых сигналов"""
    require(
        type(alpha) in (int, Q)
        and 0 <= alpha <= 1
        and type(saved) in (int, Q)
        and saved >= 0,
        "Доля и касса",
    )

    def mix(u, v):
        return alpha * u + (1 - alpha) * v

    def both(key):
        return mix(a[key], b[key])

    def vector(key):
        return tuple(mix(x, y) for x, y in zip(a[key], b[key], strict=True))

    d = vector("d")
    E = both("E")
    P, S = sides(d, E)
    gross_p, gross_s = both("P"), both("S")
    X = gross_p - P
    require(X == gross_s - S and X >= 0, "Встречные заявки")
    N, C, goal = both("nav"), both("C"), vector("target")
    cap = N + saved - F * (P + S)
    require(
        sum(goal, ZERO) + C + saved + (1 - F) * S - (1 + F) * P == cap,
        "Деньги после объединения",
    )
    require(
        max(goal, default=ZERO) <= cap / 10 + N * REL
        and sum(goal, ZERO) <= 4 * cap / 5 + N * REL,
        "Лимиты",
    )
    return dict(
        N=N,
        C=C,
        E=E,
        d=d,
        P=P,
        S=S,
        gross_p=gross_p,
        gross_s=gross_s,
        X=X,
        K=saved,
        saving=2 * F * X,
        cap=cap,
    )


def need(P, S, C, rho):
    return (1 + F) * P - C - rho * (1 - F) * S


def gaps(a, b, p, rho):
    """Положительное значение свыше EPS означает нехватку"""
    require(type(rho) in (int, Q) and 0 <= rho <= 1, "Зачет")
    separate = max(need(v["P"], v["S"], v["C"], rho) for v in (a, b))
    pool = need(p["gross_p"], p["gross_s"], p["C"], rho)
    lock = need(p["P"], p["S"], p["C"], rho)
    net = lock - p["K"]
    require(
        separate >= pool >= lock >= net
        and pool - lock == (1 + F - rho * (1 - F)) * p["X"],
        "Порядок допуска",
    )
    return dict(SEPARATE=separate, POOL=pool, LOCK=lock, NET=net)


def archive_book(src):
    def convert(v):
        return Q(str(v))

    b = book(
        convert(src["nav"]),
        map(convert, src["c"]),
        map(convert, src["x"]),
        convert(src["e"]),
    )
    require(
        abs(F * (b["P"] + b["S"]) - b["nav"] * convert(src["fee"])) <= REL * b["nav"],
        "Ставка архива",
    )
    return b


def panel(root, *, with_close=False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from r134 import feed as archive

    days = archive.DAYS[: archive.DAYS.index(archive.STRICT_END) + 1]
    require(
        len(days) == 271
        and days[0] == "1996-12-31"
        and days[-1] == "2019-06-28"
        and Q(str(archive.FEE)) == F,
        "Границы",
    )
    tape = iter(archive.events(Path(root), through=days[-2], with_close=with_close))
    saved = dict.fromkeys(PAIRS, ZERO)
    last = dict.fromkeys(BOOKS, Q(100000))
    rows = []
    for day, end in zip(days[:-1], days[1:], strict=True):
        tag, src = next(tape)
        job = src["job"]
        require(
            tag == "signal"
            and (job["day"], job["end"]) == (day, end)
            and len(set(job["keys"])) == len(job["keys"]),
            "Сигнал",
        )
        books = {k: archive_book(src["books"][k]) for k in BOOKS}
        for k, b in books.items():
            require(len(b["d"]) == len(job["keys"]), "Состав выпуска")
            if with_close or not rows:
                require(abs(b["nav"] - last[k]) <= b["nav"] * REL, "Входящий капитал")
        pairs = {}
        for name in PAIRS:
            a, b = (books[k] for k in name)
            p = merge(a, b, HALF, saved[name])
            require(gaps(a, b, p, ONE)["SEPARATE"] <= EPS, "Полный зачет")
            pairs[name] = p
            saved[name] += p["saving"]
        row = dict(day=day, end=end, ready=bool(job["ready"]), books=books, pairs=pairs)
        if with_close:
            tag, closed = next(tape)
            require(
                tag == "close" and (closed["day"], closed["end"]) == (day, end),
                "Закрытие",
            )
            for k, b in books.items():
                c = closed["books"][k]
                require(c["missing_weight"] == 0 and c["nav"] > 0, "Неполный исход")
                change = sum(
                    (
                        x * Q(str(ret))
                        for x, ret in zip(b["target"], closed["actual"], strict=True)
                        if x
                    ),
                    ZERO,
                )
                last[k] = Q(str(c["nav"]))
                require(
                    abs(b["nav"] - F * (b["P"] + b["S"]) + change - last[k])
                    <= b["nav"] * REL,
                    "Стоимость на закрытии",
                )
            row["close"] = last.copy()
        rows.append(row)
    require(next(tape, None) is None and sum(r["ready"] for r in rows) == 205, "Окно")
    return tuple(rows)
