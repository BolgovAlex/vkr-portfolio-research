"""Целые позиции и две части оплаты на одной условной отметке"""

import sys
from fractions import Fraction as Q
from pathlib import Path

ZERO, ONE = Q(0), Q(1)
F = S = Q(1, 1000)
ISSUE, STOCK = Q(1, 10), Q(4, 5)
SAFE = ONE - F * (ONE + STOCK) - S * (ONE + F) * STOCK
BOOKS = ("H", "B", "M")
SIZES = ("V", "10000", "100000")
ARMS = ("STEP", "SAFE", "WAIT", "FLOOR")
USABLE = ("FULL", "PARTIAL")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def amount(z, n):
    return sum((p * k for p, k in zip(z, n, strict=True)), ZERO)


def account(m, z, w, e=ZERO):
    """Точные известные количества, цены в долях NAV, цели и выходы"""
    m, z, w = tuple(m), tuple(z), tuple(w)
    require(
        len(m) == len(z) == len(w) and all(type(k) is int and k >= 0 for k in m),
        "Остатки",
    )
    require(all(type(v) in (Q, int) for v in (*z, *w, e)), "Только рациональные входы")
    z, w, e = tuple(map(Q, z)), tuple(map(Q, w)), Q(e)
    require(e >= 0 and all(p > 0 for p in z), "Отметки и выходы")
    require(all(0 <= v <= ISSUE for v in w) and sum(w, ZERO) <= STOCK, "Доли")
    cash = ONE - e - amount(z, m)
    require(cash >= 0, "Касса на входе")
    return dict(m=m, z=z, w=w, e=e, cash=cash)


def target(row, t):
    require(type(t) in (int, Q) and 0 <= t <= 1, "Масштаб")
    return tuple((t * w) // z for w, z in zip(row["w"], row["z"], strict=True))


def order(row, q, *, wait=False):
    """Расчет при полном исполнении по предельной цене второй покупки"""
    z, m, C = row["z"], row["m"], row["cash"]
    q = tuple(q)
    require(len(q) == len(z) and all(type(k) is int and k >= 0 for k in q), "Цель")
    buy = tuple(max(x - y, 0) for x, y in zip(q, m, strict=True))
    sell = tuple(max(y - x, 0) for x, y in zip(q, m, strict=True))
    P = amount(z, buy)
    sold = row["e"] + amount(z, sell)
    pay = (1 + F) * P
    ratio = ONE if pay <= C else (ZERO if wait else C / pay)
    first = tuple(int(k * ratio) for k in buy)
    second = tuple(k - a for k, a in zip(buy, first, strict=True))
    P1, P2 = amount(z, first), amount(z, second)
    B = ONE - F * (P + sold) - S * (1 + F) * P2
    before = C - (1 + F) * P1
    after = before + (1 - F) * sold - (1 + S) * (1 + F) * P2
    invested = amount(z, q)
    require(P1 + P2 == P and after + invested == B, "Денежное равенство")
    slack = min(
        (B * w - n * p for w, n, p in zip(row["w"], q, z, strict=True)), default=ZERO
    )
    ok = min(before, after, slack) >= 0
    return dict(
        q=q,
        sell=sell,
        first=first,
        second=second,
        P=P,
        sold=sold,
        P1=P1,
        P2=P2,
        B=B,
        before=before,
        after=after,
        invested=invested,
        ok=ok,
    )


def descend(row, *, wait=False):
    """Проверяем только разные векторы на лестнице"""
    q = target(row, ONE)
    steps = 0
    while True:
        plan = order(row, q, wait=wait)
        if plan["ok"]:
            return dict(plan, steps=steps)
        edges = tuple(
            n * p / w if n else ZERO
            for n, p, w in zip(q, row["z"], row["w"], strict=True)
        )
        boundary = max(edges, default=ZERO)
        require(boundary > SAFE, "Нарушена общая нижняя граница")
        q = tuple(n - int(v == boundary) for n, v in zip(q, edges, strict=True))
        steps += 1


def continuous(row):
    """Точный корень SPLIT на участках без смены стороны и источника денег"""
    positions = tuple(n * z for n, z in zip(row["m"], row["z"], strict=True))
    W = sum(row["w"], ZERO)

    def turnover(t):
        return sum(
            (max(ZERO, t * w - v) for w, v in zip(row["w"], positions, strict=True)),
            ZERO,
        )

    def balance(t, P):
        sold = ONE - row["cash"] + P - t * W
        D = max(ZERO, (1 + F) * P - row["cash"])
        return t + F * (P + sold) + S * D - ONE

    knots = sorted(
        {SAFE, ONE}
        | {
            v / w
            for w, v in zip(row["w"], positions, strict=True)
            if w and SAFE * w < v < w
        }
    )
    cap = row["cash"] / (1 + F)
    a = knots[0]
    pa = turnover(a)
    for b in knots[1:]:
        pb = turnover(b)
        nodes = []
        if pa < cap < pb:
            nodes.append((a + (b - a) * (cap - pa) / (pb - pa), cap))
        nodes.append((b, pb))
        for t, pt in nodes:
            left, right = balance(a, pa), balance(t, pt)
            if left <= 0 <= right:
                root = a - (t - a) * left / (right - left)
                require(balance(root, turnover(root)) == 0, "Корень SPLIT")
                return root
            a, pa = t, pt
    raise ValueError("Нет корня SPLIT")


def plans(row):
    A = continuous(row)
    return dict(
        STEP=descend(row),
        SAFE=order(row, target(row, SAFE)),
        WAIT=descend(row, wait=True),
        FLOOR=dict(order(row, target(row, A)), A=A),
    )


def weights(src):
    """Сохраненное направление с точным соблюдением верхних границ"""
    eps = Q(1, 10**10)
    norm = ONE - Q(str(src["fee"]))
    require(norm > 0, "Исходный капитал")
    w = tuple(Q(str(x)) / norm for x in src["x"])
    require(
        all(0 <= v <= ISSUE + eps for v in w) and sum(w, ZERO) <= STOCK + eps,
        "Исходные веса",
    )
    clipped = tuple(min(v, ISSUE) for v in w)
    total = sum(clipped, ZERO)
    clean = tuple(v * STOCK / total for v in clipped) if total > STOCK else clipped
    return clean, clean != w


def prepare(src, marks, ready):
    if not ready:
        return dict(status="IDLE")
    w, clipped = weights(src)
    c = tuple(Q(str(x)) for x in src["c"])
    e = Q(str(src["e"]))
    require(
        len(w) == len(marks) == len(c) and min((*c, e)) >= 0 and sum(c, ZERO) + e <= 1,
        "Состав",
    )
    require(
        all(
            (p is None and r != "OK") or (p is not None and p > 0 and r == "OK")
            for p, r in marks
        ),
        "Цена",
    )
    if any(v and p is None for v, (p, _) in zip(c, marks, strict=True)):
        return dict(status="STOP")
    if not any(w):
        return dict(status="EXIT")
    missing = sum(int(v > 0 and p is None) for v, (p, _) in zip(w, marks, strict=True))
    known = tuple(
        (a, b, p)
        for a, b, (p, _) in zip(c, w, marks, strict=True)
        if p is not None and (a or b)
    )
    variants = {}
    for size in SIZES:
        V = Q(str(src["nav"])) if size == "V" else Q(size)
        require(V > 0, "Капитал")
        z = tuple(p / V for _, _, p in known)
        m = tuple(a // unit for (a, _, _), unit in zip(known, z, strict=True))
        row = account(m, z, tuple(b for _, b, _ in known), e)
        variants[size] = dict(row, V=V, plans=plans(row))
    return dict(
        status="PARTIAL" if missing else "FULL",
        missing=missing,
        clipped=clipped,
        variants=variants,
    )


def panel(root):
    """Один и тот же порядок ключей для старых долей, целей и сигнальных цен"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from r150 import feed as old

    root = Path(root)
    days = old.DAYS
    require(
        len(days) == 106 and (days[0], days[-1]) == ("2010-08-31", "2019-05-31"),
        "Границы",
    )
    stream = iter(old.archive.signals(root, first=old.ANCHOR, through=days[-1]))
    prices = iter(old.market.pack("nominal", days, root.parent / "r127"))
    calendar = old.market.sessions(days[-1])
    pos = {day: i for i, day in enumerate(calendar)}
    prior = next(stream)
    require(prior["day"] == old.ANCHOR, "Якорь")
    rows = []
    for signal in old.frozen.signals(root, through=days[-1]):
        job = signal["job"]
        if job["day"] <= old.ANCHOR:
            continue
        current = next(stream)
        day = current["day"]
        require(
            day == job["day"] == days[len(rows) // len(BOOKS)]
            and len(set(job["keys"])) == len(job["keys"]),
            "Сигнал",
        )
        frame = dict(
            start=prior["day"],
            day=day,
            span=calendar[pos[prior["day"]] : pos[day] + 1],
            nominal=next(prices),
        )
        marks = old.quotes(prior, current, frame, job["keys"])
        for book in BOOKS:
            entry = prepare(signal["books"][book], marks, job["ready"])
            rows.append(dict(day=day, book=book, **entry))
        prior = current
    require(
        len(rows) == 318 and next(prices, None) is None and next(stream, None) is None,
        "Календарь",
    )
    return tuple(rows)
