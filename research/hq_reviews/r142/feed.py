"""Веса годовых потерь и перенос взвешенной разности на исходные месяцы"""

from collections import Counter
from fractions import Fraction
from math import fsum, isfinite, log1p, prod
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r141 import feed as base

PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
YEAR, N = base.YEAR, base.N
DAYS = base.old.DAYS[: N + 1]
CHECK = 1e-10
tail, average = base.tail, base.average


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def integral(x, y):
    """Интеграл хвостовых весов. Пересечения считают в точных дробях"""
    n = len(x)
    require(
        n > 0 and n == len(y) and all(isfinite(a) for row in (x, y) for a in row),
        "Ряд потерь",
    )
    pairs = tuple(
        (Fraction(b), Fraction(a) - Fraction(b)) for a, b in zip(x, y, strict=True)
    )
    groups = Counter(pairs)
    weights = {}
    for (offset, slope), ties in groups.items():
        above = 0
        changes = Counter()
        for (c, d), count in groups.items():
            if c > offset or (c == offset and d > slope):
                above += count
            if slope != d:
                crossing = (c - offset) / (slope - d)
                if 0 < crossing < 1:
                    changes[crossing] += count if d > slope else -count
        changes[Fraction(1)] = 0
        left = Fraction(0)
        terms = []
        for right, delta in sorted(changes.items()):
            num = max(0, min(20 * ties, n - 20 * above))
            if num:
                terms.append(float((right - left) * num / (n * ties)))
            left = right
            above += delta
        weights[offset, slope] = fsum(terms)
    w = tuple(weights[v] for v in pairs)
    require(abs(fsum(w) - 1) < 1e-12 and max(w) <= 20 / n + 1e-12, "Масса хвоста")
    return w


def mean(a, b):
    require(min(a, b) > 0 and isfinite(a) and isfinite(b), "Неположительный множитель")
    return a if a == b else (a - b) / log1p((a - b) / b)


def capture(root, rows):
    for kind, row in base.old.events(root, with_close=True, through=DAYS[-2]):
        if kind == "signal":
            current = row
        elif kind == "close":
            ready = current["job"]["ready"]
            actual = tuple(row["actual"]) if ready else ()
            require(
                all(r is not None and isfinite(r) for r in actual),
                "Нет изменения бумаги",
            )
            holdings = {k: tuple(v["x"]) for k, v in current["books"].items()}
            if not ready:
                require(not any(any(x) for x in holdings.values()), "Недопуск")
                holdings = {k: () for k in holdings}
            require(
                all(len(x) == len(actual) for x in holdings.values()), "Размер корзины"
            )
            require(bool(actual) == bool(ready), "Состав")
            rows.append((row["day"], row["end"], actual, holdings))
        yield kind, row


def verify_windows(book, rows):
    g = book["g"]
    require(len(g) == len(rows) == N and len(book["loss"]) == N - YEAR + 1, "Горизонт")
    out = []
    for i, loss in enumerate(book["loss"]):
        window = rows[i : i + YEAR]
        require(
            all(
                (d, e) == (DAYS[j], DAYS[j + 1])
                for j, (d, e, *_) in enumerate(window, i)
            ),
            "Ключ окна",
        )
        P = prod(g[i : i + YEAR])
        require(1 - P == loss, "Потеря окна")
        out.append(P)
    return tuple(out)


def pair(a, b, px, py, rows, books):
    bx, by = books[a], books[b]
    x, y = bx["loss"], by["loss"]
    w = integral(x, y)
    wx, wy = tail(x)[1], tail(y)[1]
    require(
        abs(
            average(x, wx)
            - average(y, wy)
            - fsum(p * (i - j) for p, i, j in zip(w, x, y, strict=True))
        )
        <= CHECK,
        "Разность ES",
    )
    months = []
    for t, (_, _, r, pos) in enumerate(rows):
        m = dict(
            a=pos[a],
            b=pos[b],
            r=r,
            fx=bx["fee"][t],
            fy=by["fee"][t],
            gx=bx["g"][t],
            gy=by["g"][t],
            m=fsum(r) / len(r) if r else 0.0,
        )
        for side, key in (("x", "a"), ("y", "b")):
            require(
                abs(1 + average(r, m[key]) - m["f" + side] - m["g" + side]) <= 1e-12,
                "Множитель месяца",
            )
        months.append(m)
    monthly = tuple(mean(m["gx"], m["gy"]) for m in months)
    yearly = tuple(mean(i, j) for i, j in zip(px, py, strict=True))
    k = tuple(
        fsum(w[i] * yearly[i] for i in range(max(0, t - YEAR + 1), min(t + 1, len(w))))
        / monthly[t]
        for t in range(N)
    )
    for i, scale in enumerate(yearly):
        linked = scale * fsum(
            (months[j]["gy"] - months[j]["gx"]) / monthly[j] for j in range(i, i + YEAR)
        )
        require(abs(linked - (x[i] - y[i])) <= CHECK, "Связь окна и месяцев")
    return dict(x=x, y=y, w=w, wx=wx, wy=wy, k=k, months=tuple(months))


def panel(root):
    rows = []
    p = base.assemble(capture(root, rows))
    annual = {b: verify_windows(book, rows) for b, book in p["books"].items()}
    cases = {
        a + "-" + b: pair(a, b, annual[a], annual[b], rows, p["books"])
        for a, b in PAIRS
    }
    return dict(scope=p["scope"], cases=cases)
