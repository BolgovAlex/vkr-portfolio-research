"""Границы годовых сравнений R133 без изменения состояний портфеля"""

from collections import Counter
from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction as F

from r194 import feed


YEARS = 22
RATE = F(201, 200)
RULES = ("positive", "negative", "above", "below", "inside")
CATEGORIES = ("positive", "tied", "negative", "above", "below", "inside", "boundary")


def _check(left, right):
    for path in (left, right):
        if not isinstance(path, tuple) or len(path) != YEARS + 2:
            raise ValueError("STOP size")
        for i, mark in enumerate(path):
            if not isinstance(mark, feed.Mark) or not isinstance(mark.nav, F) or mark.nav <= 0:
                raise ValueError("STOP NAV")
            try:
                day = date.fromisoformat(mark.date)
            except (TypeError, ValueError):
                raise ValueError("STOP date") from None
            if (
                type(mark.months) is not int
                or mark.months != min(12 * i, 270)
                or (day.year - 1996) * 12 + day.month - 12 != mark.months
            ):
                raise ValueError("STOP months")
    if any((a.date, a.ready) != (b.date, b.ready) for a, b in zip(left, right)):
        raise ValueError("STOP calendar")


def _widest(a, b):
    """Самый длинный отрезок, при равенстве самый ранний старт"""
    return max((a, b), key=lambda w: (0, 0) if w is None else (w[1] - w[0], -w[0]))


def _violation(values):
    """Максимальное j-i при i<j и values[j] <= values[i], два линейных прохода"""
    records = []
    for i, v in enumerate(values):
        if not records or v > values[records[-1]]:
            records.append(i)
    best = None
    for j in range(len(values) - 1, 0, -1):
        while records and values[records[-1]] >= values[j]:
            i = records.pop()
            if i < j:
                best = _widest(best, (i, j))
    return best


def _longest(ratios):
    upper, lower = [], []
    target = F(1)
    for r in ratios:
        upper.append(r / target)
        lower.append(r * target)
        target *= RATE
    return {
        "positive": _violation(ratios),
        "negative": _violation([-v for v in ratios]),
        "above": _violation(upper),
        "below": _violation([-v for v in lower]),
        "inside": _widest(_violation([-v for v in upper]), _violation(lower)),
    }


def _interval(left, right, i, j):
    months = left[j].months - left[i].months
    p = feed.growth(left, i, j) / feed.growth(right, i, j)
    # Даты отстоят друг от друга на целое число полугодий
    squared, limit = p * p, RATE ** (months // 6)
    if squared > limit:
        band = "above"
    elif squared < 1 / limit:
        band = "below"
    elif squared == limit or squared == 1 / limit:
        band = "boundary"
    else:
        band = "inside"
    return {
        "i": i,
        "j": j,
        "months": months,
        "start": left[i].date,
        "end": left[j].date,
        "sign": "positive" if p > 1 else "negative" if p < 1 else "tied",
        "band": band,
        "ratio": p,
    }


def _bp(row):
    p = row["ratio"]
    return format(120000 * (D(p.numerator) / p.denominator).ln() / row["months"], ".18f")


def _view(row):
    return {k: v for k, v in row.items() if k != "ratio"} | {"annual_bp": _bp(row)}


def _counts(rows):
    counts = Counter(v for row in rows for v in (row["sign"], row["band"]))
    return {"n": len(rows), **{key: counts[key] for key in CATEGORIES}}


def _year(rows):
    # При одной длине порядок годовых темпов совпадает с порядком отношений
    low = min(rows, key=lambda x: x["ratio"])
    high = max(rows, key=lambda x: x["ratio"])
    return {
        **_counts(rows),
        "low_bp": _bp(low),
        "high_bp": _bp(high),
        "low_i": low["i"],
        "high_i": high["i"],
    }


def frontier(left, right):
    """Минимумы на полных годах и отдельная проверка тех же сроков до июня"""
    _check(left, right)
    longest = _longest([left[i].nav / right[i].nav for i in range(YEARS + 1)])
    minimum, evidence = {}, {}
    for key, bad in longest.items():
        first = 1 if bad is None else bad[1] - bad[0] + 1
        starts = YEARS + 1 - first
        minimum[key] = first if starts else None
        evidence[key] = {
            "starts": starts,
            "windows": starts * (starts + 1) // 2,
            "reason": "FULL_LENGTH_FAILS" if not starts else "ALL" if bad is None else "FROM_MINIMUM",
            "counterexample": None if bad is None else _view(_interval(left, right, *bad)),
        }

    # Отдельная таблица для каждого срока, минимум уже найден без этой таблицы
    full = {str(k): [] for k in range(1, YEARS + 1)}
    june = []
    for i, j in feed.windows():
        row = _interval(left, right, i, j)
        if j <= YEARS:
            full[str(j - i)].append(row)
        else:
            june.append(row)

    checks = {}
    for key in RULES:
        limit = minimum[key]
        if limit is None:
            checks[key] = None
            continue
        eligible = [r for r in june if r["months"] >= 12 * limit]
        hits = _counts(eligible)[key]
        checks[key] = {"n": len(eligible), "hits": hits, "all": hits == len(eligible)}
    return {
        "status": "PASS",
        "years": {length: _year(rows) for length, rows in full.items()},
        "minimum": minimum,
        "evidence": evidence,
        "suffix": {**_counts(june), "from_minimum": checks, "rows": [_view(r) for r in june]},
    }


def study():
    books = feed.books()
    return {pair: frontier(books[pair[0]], books[pair[2]]) for pair in feed.PAIRS}
