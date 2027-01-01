"""Сдвиг цены исполнения на общем календаре при заданных долях R132"""

from math import fsum, isclose, isfinite, log, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as previous

BOOKS = previous.BOOKS
DAYS = previous.DAYS[: previous.DAYS.index(previous.STRICT_END) + 1]
PAIRS = ("HM", "HE", "HB", "BM")
K = 27
GRID = ((3, 10), (3, 1), (3, 25), (3, 50), (3, 100), (10, 10))
RATES = tuple(sorted({(f, q) for f, s in GRID for q in (0, s / 10, s)}))
EPS = 1e-10
TIE = 1e-8
DELTA = log1p(0.005) / 12
START = 100000.0


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def point(c, e, w, fee_bp, bp):
    """Покупки, продажи и расходы в долях капитала до сделок"""
    require((fee_bp, bp) in RATES, "Ставка вне плана")
    require(
        len(c) == len(w)
        and all(0 <= v <= 1 + EPS for v in c)
        and 0 <= e <= 1 + EPS
        and e + fsum(c) <= 1 + EPS,
        "Входящие позиции",
    )
    require(
        all(0 <= v <= 0.1 + EPS for v in w) and fsum(w) <= 0.8 + EPS, "Целевые доли"
    )
    s = bp / 10000
    f = fee_bp / 10000
    A = 1.0
    for _ in range(16):
        trades = tuple(A * y - x for x, y in zip(c, w, strict=True))
        buys = fsum(x for x in trades if x > 0)
        sells = e + fsum(-x for x in trades if x < 0)
        fee = f * ((1 + s) * buys + (1 - s) * sells)
        slip = s * (buys + sells)
        scale = 1 - fee - slip
        if abs(A - scale) <= 1e-15 and 0 < A <= 1:
            payment = buys * (1 + s) * (1 + f)
            proceeds = sells * (1 - s) * (1 - f)
            balance = 1 - fsum(c) - e + proceeds - payment
            require(
                abs(balance - A * (1 - fsum(w))) <= 1e-12 and balance >= -EPS,
                "Баланс покупок",
            )
            return dict(
                A=A,
                buys=buys,
                sells=sells,
                fee=fee,
                slip=slip,
                payment=payment,
                proceeds=proceeds,
            )
        A = scale
    raise ValueError("Уравнение расходов не сошлось")


def decision(item):
    """Все ставки считаются только по текущему состоянию и сохраненной цели"""
    c, e = item["c"], item["e"]
    base = 1 - item["fee"]
    require(0 < base <= 1, "Комиссия архива")
    w = tuple(x / base for x in item["x"])
    points = {(f, s): point(c, e, w, f, s) for f, s in RATES}
    require(abs(points[3, 0]["A"] - base) <= 1e-12, "Баланс архива")
    for (f, s), p in points.items():
        p["z"] = log(p["A"] / points[f, 0]["A"])
        require(p["z"] <= 1e-12, "Сдвиг уменьшил расходы")
    return dict(cash=1 - e - fsum(c), weight=fsum(w), points=points), w


def outcome(w, actual):
    """Неизвестный ответ допустим лишь при нулевой позиции"""
    require(len(w) == len(actual), "Число исходов")
    terms = []
    for v, r in zip(w, actual, strict=True):
        if r is None:
            require(v == 0, "Нет исхода положительной доли")
        else:
            require(isfinite(r) and r >= -1, "Изменение цены")
            terms.append(v * r)
    G = 1 + fsum(terms)
    require(isfinite(G) and G > 0, "Множитель до расходов")
    return G


def panel(root):
    """Только 270 закрытых переходов, без ключей выпусков в выдаче"""
    require(
        len(DAYS) == 271 and DAYS[-1] == "2019-06-28" and previous.FEE == 0.0003,
        "Архив и окно",
    )
    tape = iter(previous.events(Path(root), with_close=True, through=DAYS[-2]))
    rows = []
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        kind, src = next(tape)
        job = src["job"]
        require(kind == "signal" and (job["day"], job["end"]) == (day, end), "Сигнал")
        pending = {b: decision(src["books"][b]) for b in BOOKS}
        kind, closed = next(tape)
        require(
            kind == "close" and (closed["day"], closed["end"]) == (day, end), "Закрытие"
        )
        books = {}
        for b, (entry, w) in pending.items():
            G = outcome(w, closed["actual"])
            check = closed["books"][b]
            require(
                check["missing_weight"] == 0
                and isclose(
                    entry["points"][3, 0]["A"] * G,
                    check["multiplier"],
                    rel_tol=1e-12,
                    abs_tol=1e-12,
                ),
                "Множитель архива",
            )
            books[b] = dict(entry, G=G)
        rows.append(dict(day=day, end=end, ready=bool(job["ready"]), books=books))
    require(
        next(tape, None) is None and sum(bool(r["ready"]) for r in rows) == 205, "Охват"
    )
    return tuple(rows)


def effects(rows, pair, fee_bp, bp):
    """Изменения накопленной разности логарифмов при выборе каждого месяца"""
    require(pair in PAIRS, "Пара")
    i, j = pair
    return tuple(
        r["books"][i]["points"][fee_bp, bp]["z"]
        - r["books"][j]["points"][fee_bp, bp]["z"]
        for r in rows
    )


def calendar(rows, pair, fee_bp, bp, k=K, side="low", *, exact=False):
    """Индексы общего календаря в хронологическом порядке"""
    require(
        side in ("low", "high") and type(k) is int and 0 <= k <= len(rows),
        "Граница или бюджет",
    )
    delta = effects(rows, pair, fee_bp, bp)
    order = sorted(range(len(rows)), key=delta.__getitem__, reverse=side == "high")
    sign = 1 if side == "low" else -1
    return tuple(sorted(i for i in order[:k] if exact or sign * delta[i] < 0))


def logs(rows, book, fee_bp, bp, dates=()):
    """Изменения логарифма капитала книги по общему сценарию"""
    use = set(dates)
    require(
        len(use) == len(dates)
        and all(type(i) is int and 0 <= i < len(rows) for i in use),
        "Календарь стресса",
    )
    path = []
    for i, r in enumerate(rows):
        b = r["books"][book]
        rate = bp if i in use else 0
        path.append(log(b["G"] * b["points"][fee_bp, rate]["A"]))
    return tuple(path)


def gap(rows, pair, fee_bp, bp, dates=()):
    """Логарифм отношения конечных капиталов, без умножения на 10 000"""
    i, j = pair
    return fsum(
        x - y
        for x, y in zip(
            logs(rows, i, fee_bp, bp, dates),
            logs(rows, j, fee_bp, bp, dates),
            strict=True,
        )
    )
