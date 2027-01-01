"""Оплата известных позиций при сохранении акций с неизвестной ценой"""

import sys
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r165 import feed as lots
from r165.feed import BOOKS, ISSUE, ONE, SAFE, STOCK, ZERO, F, S, amount, require

BPS = (0, 10, 100, 500, 1000)
PRIMARY = 100
MODES = ("TARGET", "LIMIT")
SCOPE = {"H": 77, "M": 75, "B": 86}


def account(m, z, w, e, frozen):
    """frozen - пары верхней границы исходного номинала и целевого веса"""
    row = lots.account(m, z, w, e)
    frozen = tuple(frozen)
    require(
        frozen and all(type(v) in (int, Q) for pair in frozen for v in pair), "Границы"
    )
    frozen = tuple((Q(c), Q(goal)) for c, goal in frozen)
    require(
        all(c > 0 and ZERO <= goal <= ISSUE for c, goal in frozen),
        "Замороженные позиции",
    )
    U = sum((c for c, _ in frozen), ZERO)
    W = sum(row["w"], ZERO)
    require(
        sum((goal for _, goal in frozen), W) <= STOCK and row["cash"] >= U,
        "Касса и доли",
    )
    return dict(row, frozen=frozen, U=U, W=W, cash=row["cash"] - U)


def package(row, bp=PRIMARY):
    """Целые количества и платежи до стрессовой переоценки"""
    require(type(bp) is int and bp in BPS, "Режим планирования")
    h = Q(bp, 10000)
    U, W = row["U"], row["W"]
    t = (
        max(ZERO, min(SAFE - h * U, (STOCK * SAFE - (ONE + (ONE - STOCK) * h) * U) / W))
        if W
        else ZERO
    )
    q = lots.target(row, t)
    sell = tuple(max(a - b, 0) for a, b in zip(row["m"], q, strict=True))
    buy = tuple(max(b - a, 0) for a, b in zip(row["m"], q, strict=True))
    z = row["z"]
    sold = row["e"] + amount(z, sell)
    P = amount(z, buy)
    pay = (1 + F) * P
    ratio = ONE if pay <= row["cash"] else row["cash"] / pay
    first = tuple(int(b * ratio) for b in buy)
    second = tuple(b - a for b, a in zip(buy, first, strict=True))
    P1, P2 = amount(z, first), amount(z, second)
    K = amount(z, q)
    before = row["cash"] - (1 + F) * P1
    after = before + (1 - F) * sold - (1 + F) * (1 + S) * P2
    B = ONE - F * (P + sold) - S * (1 + F) * P2
    require(P1 + P2 == P and after + K + U == B and B >= SAFE, "Баланс заявки")
    return dict(
        t=t,
        q=q,
        sell=sell,
        first=first,
        second=second,
        K=K,
        sold=sold,
        P=P,
        P1=P1,
        P2=P2,
        B=B,
        before=before,
        after=after,
        action=any(buy) or any(sell),
    )


def constraints(row, p, mode):
    """Каждый запас равен свободному члену за вычетом h, умноженного на наклон"""
    require(mode in MODES, "Правило")
    U = row["U"]
    B = p["B"]
    yield "money", min(p["before"], p["after"]), ZERO
    for qty, z, w in zip(p["q"], row["z"], row["w"], strict=True):
        if w or qty:
            yield "known", B * w - qty * z, w * U
    yield "stocks", STOCK * B - p["K"] - U, (ONE - STOCK) * U
    for c, goal in row["frozen"]:
        a = goal if mode == "TARGET" else ISSUE
        yield "frozen", a * B - c, (ONE - 2 * a) * c + a * U


def failures(row, p, mode, bp):
    require(type(bp) is int and 0 <= bp <= 10000, "Переоценка")
    return frozenset(
        key
        for key, left, slope in constraints(row, p, mode)
        if left < Q(bp, 10000) * slope
    )


def radius(row, p, mode):
    """Радиус в долях, None означает отказ даже при нулевом сдвиге"""
    upper = ONE
    for _, left, slope in constraints(row, p, mode):
        if left < 0:
            return None
        if slope:
            upper = min(upper, left / slope)
    return upper


def prepare(src, marks, ready):
    if not ready:
        return None
    c = tuple(Q(str(a)) for a in src["c"])
    require(len(c) == len(marks) and all(a >= 0 for a in c), "Состав")
    require(
        all(
            (p is None and why != "OK") or (p is not None and why == "OK" and p > 0)
            for p, why in marks
        ),
        "Цена",
    )
    if not any(a > 0 and price is None for a, (price, _) in zip(c, marks, strict=True)):
        return None
    w, _ = lots.weights(src)
    e = Q(str(src["e"]))
    V = Q(str(src["nav"]))
    require(len(w) == len(c) and V > 0 and sum(c, ZERO) + e <= 1, "Вход")
    known = []
    frozen = []
    for a, b, (price, _) in zip(c, w, marks, strict=True):
        if price is None:
            if a > 0:
                frozen.append((a, b))
        elif a or b:
            unit = price / V
            known.append((a // unit, unit, b))
    m, z, goals = zip(*known) if known else ((), (), ())
    row = account(m, z, goals, e, frozen)
    return dict(row, plans={bp: package(row, bp) for bp in BPS})


def panel(root):
    """Один и тот же порядок ключей для старых долей, целей и сигнальных цен"""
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
    count = 0
    for signal in old.frozen.signals(root, through=days[-1]):
        job = signal["job"]
        if job["day"] <= old.ANCHOR:
            continue
        current = next(stream)
        day = current["day"]
        require(
            day == job["day"] == days[count]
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
            if entry is not None:
                rows.append(dict(day=day, book=book, **entry))
        prior = current
        count += 1
    require(
        count == len(days)
        and next(prices, None) is None
        and next(stream, None) is None,
        "Календарь",
    )
    require(
        Counter(r["book"] for r in rows) == SCOPE
        and len({(r["day"], r["book"]) for r in rows}) == 238,
        "Срез остановок R165",
    )
    return tuple(rows)
