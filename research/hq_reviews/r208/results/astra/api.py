"""R208. Симметричное разложение разницы дневных изменений капитала"""

from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r208 import feed


FACTORS = ("capital", "exposure", "selection")
MONEY = ("gap", "fee", "earned", "net")
UNKNOWN = "UNKNOWN"


def _book(c):
    """X и движение цены относятся к оставшимся после сделки акциям"""
    start = c["opening"]
    v = start["nav"]
    x = price = gap = fee = earned = old_equity = 0
    for a in c["assets"].values():
        h, qty, q, sent = a["h"], a["l"], a["q"], a["sent"]
        m, p = a["m"], a["p"]
        feed.require(h >= 0 and qty == h + q and qty >= 0
                     and min(0, sent) <= q <= max(0, sent), "количества")
        if ((h or qty) and m is None or qty and a["v"] is None or q and p is None
                or a["earned"] is None or a["fee"] is None):
            raise ValueError("UNKNOWN денежный вклад")
        if h or qty:
            feed.require(m > 0, "исходная отметка")
            old_equity += h * m
            x += qty * m
        if qty:
            price += qty * (a["v"] - m)
        if q:
            feed.require(p > 0, "цена исполнения")
            gap += q * (p - m)
        else:
            feed.require(p is None and not a["fee"], "отсутствие сделки")
        fee += a["fee"]
        earned += a["earned"]

    net = price - gap + earned - fee
    feed.require(old_equity == start["equity"] and x + price == c["equity"],
                 "стоимость позиций")
    feed.require(price - gap == c["price_change"] and earned == c["earned"]
                 and fee == c["fee"] and net == c["nav"] - v, "изменение капитала")
    return v, x, price, gap, fee, earned, net


def _split(left, right):
    """Среднее по шести порядкам замены факторов справа налево"""
    def factors(v, x, price):
        return Fraction(v), Fraction(x, v), Fraction(price, x)

    if 0 in left[:2] or 0 in right[:2]:
        return dict.fromkeys(FACTORS, UNKNOWN)
    a, b = factors(*left), factors(*right)
    parts = {}
    for i, key in enumerate(FACTORS):
        j, k = (i + 1) % 3, (i + 2) % 3
        weight = (2 * a[j] * a[k] + a[j] * b[k]
                  + b[j] * a[k] + 2 * b[j] * b[k]) / 6
        parts[key] = (a[i] - b[i]) * weight
    feed.require(sum(parts.values()) == left[2] - right[2], "разложение цены")
    return {key: str(value) for key, value in parts.items()}


def attribution(left, right) -> dict:
    """Слева минус справа, расходы до вычитания, суммы в миллионных USD"""
    feed.require(all(left[k] == right[k] for k in ("date", "previous", "phase"))
                 and left["previous"] < left["date"], "пара переходов")
    for key in left["assets"].keys() & right["assets"].keys():
        for mark in ("m", "v"):
            a, b = left["assets"][key][mark], right["assets"][key][mark]
            feed.require(a is None or b is None or a == b, "расхождение отметок")

    l_book, r_book = _book(left), _book(right)
    result: dict = _split(l_book[:3], r_book[:3])
    for key, a, b in zip(MONEY, l_book[3:], r_book[3:], strict=True):
        result[key] = a - b
    return result


def _exact(value):
    """У годовой дроби бывает больше 4300 цифр, лимит Python не меняем"""
    try:
        return str(value)
    except ValueError:
        # Decimal из целого точен при любой точности контекста
        return f"{Decimal(value.numerator)}/{Decimal(value.denominator)}"


def _window(rows, values):
    first, last = rows[0], rows[-1]
    opening = first[0]["opening"]["nav"] - first[1]["opening"]["nav"]
    closing = last[0]["nav"] - last[1]["nav"]
    total = {k: sum(day[k] for day in values) for k in MONEY}
    feed.require(opening + total["net"] == closing, "остаток за период")
    before = total["net"] + total["gap"] + total["fee"]
    price = before - total["earned"]
    result: dict = dict(days=len(rows), opening=opening, closing=closing, price=price,
                        before_execution=before, execution_flip=before * total["net"] < 0,
                        **total)
    if any(day["selection"] == UNKNOWN for day in values):
        result.update(dict.fromkeys((*FACTORS, "selection_matches_net"), UNKNOWN))
        return result

    parts = {k: sum(Fraction(day[k]) for day in values) for k in FACTORS}
    feed.require(sum(parts.values()) == price, "разложение за период")
    result.update({k: _exact(v) for k, v in parts.items()})
    selection, net = parts["selection"], total["net"]
    result["selection_matches_net"] = selection * net > 0 or selection == net == 0
    return result


def _leaders(rows, values):
    """Дни с наибольшим положительным и отрицательным вкладом состава"""
    if any(day["selection"] == UNKNOWN for day in values):
        return UNKNOWN
    items = [(left["date"], Fraction(day["selection"]))
             for (left, _), day in zip(rows, values, strict=True)]

    def dates(sign):
        ordered = sorted(items, key=lambda x: -sign * x[1])
        return [date for date, value in ordered[:3] if value * sign > 0]

    return dict(positive=dates(1), negative=dates(-1))


def study() -> dict:
    cases, summary = {}, {}
    for pair in feed.PAIRS:
        rows = list(feed.matched(pair))
        feed.require(len(rows) == 252, "длина счета")
        previous = None
        for left, right in rows:
            key = pair + "/" + left["date"]
            phase = feed.LATE if left["date"] >= feed.FIRST_SCENARIO else feed.EARLY
            feed.require(left["phase"] == phase, key)
            if previous:
                for old, new in zip(previous, (left, right)):
                    feed.require(old["date"] == new["previous"]
                                 and old["nav"] == new["opening"]["nav"], key)
            try:
                cases[key] = attribution(left, right)
            except ValueError as exc:
                raise ValueError(f"{exc} {key}") from None
            previous = left, right

        for window in feed.WINDOWS:
            group = [r for r in rows if window == feed.ALL or r[0]["phase"] == window]
            values = [cases[pair + "/" + left["date"]] for left, _ in group]
            totals = _window(group, values)
            if pair == "B-H":
                totals["selection_dates"] = _leaders(group, values)
            summary[pair + "/" + window] = totals
    return dict(cases=cases, summary=summary)
