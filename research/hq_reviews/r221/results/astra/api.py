"""R221. ES95 по годам при неизменной конечной сумме"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from itertools import product
from math import isqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r221 import feed


def _decimal(x):
    return D(x.numerator) / x.denominator


def _fmt(x, digits=12):
    with localcontext() as ctx:
        ctx.prec = 70
        return format(_decimal(x), f".{digits}f")


def _rates(rows):
    return {r["year"]: F(r["close_usd"]) / F(r["open_usd"]) for r in rows}


def _tail(g):
    i, j = sorted(g, key=lambda y: (g[y], y))[:2]
    n = len(g)
    es = 1 - (20 * g[i] + (n - 20) * g[j]) / n
    return es, i, j


def evaluate(c):
    """Два наихудших года, включая дробную часть второго"""
    n = {"STRICT": 22, "FLAT": 25}[c["id"]]
    feed.require((c["years"], c["months"], c["fee_bp"]) == (n, 12 * n, 3), "срок")
    books = {}
    for k in feed.BOOKS:
        g = _rates(c["books"][k])
        feed.require(tuple(g) == tuple(range(1997, 1997 + n)) and min(g.values()) > 0, "ряд")
        es, i, j = _tail(g)
        books[k] = {
            "es95_pct": _fmt(100 * es),
            "worst_year": i, "worst_loss_pct": _fmt(100 * (1 - g[i])),
            "next_year": j, "next_loss_pct": _fmt(100 * (1 - g[j])),
        }
    return {"status": "OK", "years": n, "months": 12 * n, "books": books}


def _stress(g, u, v):
    return g | {2019: g[2019] * u, 2020: g[2020] * v / u, 2021: g[2021] / v}


def _minimum(g, q):
    """Минимум (4g_i + g_j)^2 и квадраты множителей u, v для 25 лет"""
    low = F(1) / q
    candidates = []
    for u, v in product((low, q), repeat=2):
        changed = _stress(g, u, v)
        x, y = sorted(changed.values())[:2]
        candidates.append(((4 * x + y) ** 2, u ** 2, v ** 2))

    # Две пары соседних лет допускают минимум A*t + B/t внутри стороны
    for w, z in ((4, 1), (1, 4)):
        a, b = w * g[2019], z * g[2020] * low
        if low ** 2 < b / a < q ** 2:
            candidates.append((4 * a * b, b / a, low ** 2))
        a, b = w * g[2020] * low, z * g[2021]
        if low ** 2 < b / a < q ** 2:
            candidates.append((4 * a * b, q ** 2, b / a))
    return min(candidates)


def _coordinate(square, q):
    # Корень округляем вниз, на нижней границе смещаем округление внутрь
    scale = 10 ** 24
    floor = isqrt(square.numerator * scale ** 2 // square.denominator)
    x = F(floor, scale)
    if x < 1 / q:
        x += F(1, scale)
    feed.require(1 / q <= x <= q, "свидетель")
    return _fmt(x, 24)


def _point(g, q):
    s, u2, v2 = _minimum(g, q)
    with localcontext() as ctx:
        ctx.prec = 70
        pct = 100 - 20 * _decimal(s).sqrt()
    return {
        "worst_pct": format(pct, ".12f"),
        "u": _coordinate(u2, q), "v": _coordinate(v2, q),
    }


def _first(g):
    limit = F(feed.LIMIT)
    boundary = (5 * (1 - limit)) ** 2

    def over(q):
        return _minimum(g, q)[0] < boundary

    if over(F(1)):
        return dict(status="BASE", lo_q="1", hi_q="1", u="1", v="1")
    if not over(F(3)):
        return {"status": "NONE"}

    scale = 10 ** 12
    lo, hi = scale, 3 * scale
    while hi - lo > 1:
        mid = (hi + lo) // 2
        if over(F(mid, scale)):
            hi = mid
        else:
            lo = mid
    q = F(hi, scale)
    p = _point(g, q)
    es, _, _ = _tail(_stress(g, F(p["u"]), F(p["v"])))
    if es <= limit:
        return {"status": "UNKNOWN", "reason": "Недостаточно точности примера"}
    return {
        "status": "BRACKET", "lo_q": _fmt(F(lo, scale)), "hi_q": _fmt(q),
        "u": p["u"], "v": p["v"],
    }


def _bridge(g):
    first = _first(g)
    results = {
        "first": first,
        "grid": {q: _point(g, F(q)) for q in feed.GRID},
    }
    if first["status"] in ("BASE", "BRACKET"):
        _, i, j = _tail(_stress(g, F(first["u"]), F(first["v"])))
        results["first_years"] = [i, j]
    return results


def _ru(x, digits):
    return format(D(x), f".{digits}f").replace(".", ",")


def _panel(cases, books):
    rows = []
    for k in ("B", "M", "H", "E"):
        first = books[k]["first"]
        label = {"BASE": "Уже при 1", "NONE": "Нет до 3", "UNKNOWN": "Неизвестен"}
        q = _ru(first["hi_q"], 6) if first["status"] == "BRACKET" else label[first["status"]]
        years = books[k].get("first_years", [])
        rows.append([
            k,
            _ru(cases["STRICT"]["books"][k]["es95_pct"], 3),
            _ru(cases["FLAT"]["books"][k]["es95_pct"], 3),
            _ru(books[k]["grid"]["1.25"]["worst_pct"], 3),
            q, " / ".join(map(str, years)) or "-",
        ])
    return {
        "title": "При каком изменении оценок ES95 за 25 лет может превысить 25%?",
        "answer": (
            f"При q = 1,25 наибольшая средняя потеря худших 5% составляет "
            f"{rows[0][3]}% у B и {rows[1][3]}% у M при том же финише каждого счета"
        ),
        "columns": [
            "Счет", "22 года, %", "25 лет, %", "Максимум при q = 1,25, %",
            "Порог q, прибл.", "Годы при превышении, 80% / 20%",
        ],
        "rows": rows,
        "note": (
            "Полные календарные годы за 1997-2018 и 1997-2021. Во втором случае оценки "
            "на конец 2019 и 2020 можно умножить на числа от 1/q до q. "
            "Годы хвоста указаны для примера сразу за точным порогом. "
            "Для ES95 четверть служит ориентиром. Лимит S01 относится к VaR95"
        ),
    }


def study():
    inputs = {c["id"]: c for c in feed.cases()}
    cases = {key: evaluate(c) for key, c in inputs.items()}
    books = {k: _bridge(_rates(inputs["FLAT"]["books"][k])) for k in feed.BOOKS}
    b, m = books["B"], books["M"]
    diff = D(b["grid"]["1.25"]["worst_pct"]) - D(m["grid"]["1.25"]["worst_pct"])
    return {
        "cases": cases,
        "bridge": {"books": books},
        "summary": {
            "scope": "FLAT_FIXED_FINISH_25_YEARS",
            "metric": "ES95",
            "reference_pct": _fmt(100 * F(feed.LIMIT)),
            "B_first": b["first"], "M_first": m["first"],
            "q": "1.25", "B_minus_M_pp": format(diff, "f"),
        },
        "panel": _panel(cases, books),
    }
