"""Допустимый масштаб при худшем из смешанных прогнозов месячного риска"""

from collections import Counter
from fractions import Fraction as Q
from pathlib import Path
import sys

ZERO, ONE = Q(0), Q(1)
F = Q(3, 10000)
BUDGET = Q(1, 20)
EPS = Q(1, 10**10)
GRID = 10000
BOOKS = ("H", "M", "B")
ARMS = ("H", "B", "MIX", "MAX", "ROBUST")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def q(x):
    return Q(str(x))


def raw_loss(x, r):
    require(
        len(x) == len(r) and all(v is not None and v >= -1 for v in r),
        "Изменения выпусков",
    )
    return -sum((u * v for u, v in zip(x, r, strict=True)), ZERO)


def risks(h, b):
    """Два закона потери до комиссии. В точках излома нужны массы выше порога"""
    require(
        len(h) == len(b) > 0 and all(type(z) in (int, Q) for z in (*h, *b)), "Законы"
    )
    n = len(h)
    ch, cb = Counter(h), Counter(b)
    rows = []
    sh = sb = ZERO
    nh = nb = 0
    for v in sorted(ch.keys() | cb.keys(), reverse=True):
        t = Q(v)
        a = t + 20 * (sh - nh * t) / n
        z = t + 20 * (sb - nb * t) / n
        rows.append((t, a, z))
        sh += ch[v] * t
        nh += ch[v]
        sb += cb[v] * t
        nb += cb[v]
    rh = min(u for t, u, v in rows)
    rb = min(v for t, u, v in rows)
    mix = min((u + v) / 2 for t, u, v in rows)
    best = min((max(u, v), t) for t, u, v in rows)
    for (t, a, b0), (s, c, d) in zip(rows, rows[1:]):
        if (a - b0) * (c - d) < 0:
            w = (a - b0) / (a - b0 - c + d)
            best = min(best, (a + w * (c - a), t + w * (s - t)))
    upper, threshold = best
    require(upper >= max(rh, rb, mix) and mix >= (rh + rb) / 2, "Порядок ES")
    return dict(H=rh, B=rb, MIX=mix, MAX=max(rh, rb), ROBUST=upper), threshold


def trade(book, k):
    """Доли от капитала перед ребалансировкой. k в базисных пунктах масштаба"""
    require(type(k) is int and 0 <= k <= GRID, "Масштаб")
    alpha = Q(k, GRID)
    goal = tuple(alpha * x for x in book["x"])
    d = tuple(w - v for w, v in zip(goal, book["c"], strict=True))
    buys = sum((z for z in d if z > 0), ZERO)
    sales = sum((-z for z in d if z < 0), book["e"])
    fee = F * (buys + sales)
    cap = ONE - fee
    cash = cap - sum(goal, ZERO)
    allowed = (
        cap > 0
        and cash >= 0
        and 10 * max(goal, default=ZERO) <= cap
        and 5 * sum(goal, ZERO) <= 4 * cap
    )
    return dict(
        alpha=alpha,
        d=d,
        buys=buys,
        sales=sales,
        fee=fee,
        cap=cap,
        cash=cash,
        allowed=allowed,
    )


def fits(plan, risk):
    return plan["allowed"] and plan["alpha"] * risk + plan["fee"] <= BUDGET


def choose(book):
    cache = {}

    def plan(k):
        if k not in cache:
            cache[k] = trade(book, k)
        return cache[k]

    result = {}
    for arm in ARMS:
        risk = book["risk"][arm]
        require(fits(plan(0), risk), "Нет допуска даже в деньгах")
        lo, hi = 0, GRID + 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if fits(plan(mid), risk):
                lo = mid
            else:
                hi = mid
        result[arm] = lo
    require(
        result["MAX"] == min(result["H"], result["B"])
        and result["ROBUST"] <= min(result["MAX"], result["MIX"]),
        "Вложенность",
    )
    return result


def signal(key, item, paths):
    x, c = tuple(map(q, item["x"])), tuple(map(q, item["c"]))
    e = q(item["e"])
    require(
        len(c) == len(x) == len(paths["H"][0])
        and min((*x, *c, e)) >= 0
        and sum(c, ZERO) + e <= 1,
        "Доли",
    )
    losses = {law: tuple(raw_loss(x, r) for r in mat) for law, mat in paths.items()}
    risk, t = risks(losses["H"], losses["B"])
    book = dict(key=key, x=x, c=c, e=e, losses=losses, risk=risk, t=t)
    full = trade(book, GRID)
    require(
        abs(full["fee"] - q(item["fee"])) <= EPS
        and 10 * max(x) <= full["cap"] + 10 * EPS
        and 5 * sum(x, ZERO) <= 4 * full["cap"] + 5 * EPS,
        "Архивная цель",
    )
    book["k"] = choose(book)
    return book


def panel(root, *, with_close=False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from r134 import feed as archive

    days = archive.DAYS[: archive.DAYS.index(archive.STRICT_END) + 1]
    require(
        len(days) == 271
        and days[0] == "1996-12-31"
        and days[-1] == "2019-06-28"
        and q(archive.FEE) == F,
        "Границы",
    )
    tape = iter(archive.events(Path(root), through=days[-2], with_close=with_close))
    rows = []
    for day, end in zip(days[:-1], days[1:], strict=True):
        tag, src = next(tape)
        job = src["job"]
        require(tag == "signal" and (job["day"], job["end"]) == (day, end), "Сигнал")
        ready = bool(job["ready"])
        books = {}
        if ready:
            require(
                len(set(job["keys"])) == len(job["keys"]) and max(job["dates"]) <= day,
                "Состав и прошлое",
            )
            paths = {}
            for law, nodes in (("H", archive.historical(job)), ("B", src["nodes"])):
                r = archive.scenarios(job, nodes)
                require(
                    r.shape == (len(job["history"]), len(job["keys"])), "Размерность"
                )
                paths[law] = tuple(tuple(map(q, v)) for v in r)
            books = {k: signal(k, src["books"][k], paths) for k in BOOKS}
        row = dict(day=day, end=end, ready=ready, books=books)
        if with_close:
            tag, close = next(tape)
            require(
                tag == "close" and (close["day"], close["end"]) == (day, end),
                "Закрытие",
            )
            if ready:
                require(all(x is not None for x in close["actual"]), "Пропущен исход")
                actual = tuple(map(q, close["actual"]))
                for k, book in books.items():
                    loss = raw_loss(book["x"], actual)
                    ref = close["books"][k]
                    require(
                        ref["missing_weight"] == 0
                        and abs(
                            ONE - loss - trade(book, GRID)["fee"] - q(ref["multiplier"])
                        )
                        <= EPS,
                        "Исход",
                    )
                    book["actual_loss"] = loss
        rows.append(row)
    require(next(tape, None) is None and sum(r["ready"] for r in rows) == 205, "Окно")
    return tuple(rows)
