"""Предельный радиус независимой переоценки при фиксированных целых заявках"""

from fractions import Fraction as Q

from r151 import feed


def _lines(row, n):
    """Каждая пара (a, s) задает запас a − sd, минимум берется по строкам поля"""
    zero, f, k = feed.ZERO, feed.F, feed.KEEP
    base = feed.scores(row, n, zero, short=True)
    total = row["C"]
    top = max(row["frozen"], default=zero)
    h = w = zero
    for x, z, m, t in zip(feed.mark(row, n), row["z"], row["m"], n, strict=True):
        if z is not None:
            missed = z if m > t else zero
            h = max(h, x + missed)
            # У выпуска своя недопродажа увеличивает капитал на сэкономленную комиссию
            w = max(w, x + (1 - f / 10) * missed)

    lines = {"free": ((base["free"], zero),),
             "stocks": ((base["stocks"], total / 5),)}
    beta = k * (1 - f)
    for name, rate in (("due", k), ("past", beta), ("current", beta)):
        # При d = 0 общий запас уже вычел максимум. Возвращаем его до разделения ветвей
        start = base[name] + rate * max(h, top)
        slope = (k - rate) * total if name == "current" else rate * total
        second = slope + rate * top if name == "current" else rate * (total - top)
        lines[name] = ((start - rate * h, slope), (start - rate * top, second))

    capital_tenth = base["issuer"] + max(w, top)
    lines["issuer"] = ((capital_tenth - w, total / 10),
                       (capital_tenth - top, (total + 8 * top) / 10))
    return lines


def radius(row, arm, n=None):
    """Наибольший допустимый d, включая границу. None означает отказ уже при d = 0"""
    if n is None:
        n = row["plans"][arm]["n"]
    limit = Q(1)
    for constraints in _lines(row, n).values():
        for start, slope in constraints:
            if start < 0:
                return None
            if slope > 0:
                limit = min(limit, start / slope)
    return limit
