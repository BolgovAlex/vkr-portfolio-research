"""Вклады по завершенным отрезкам счетов R67, без формирования решений"""

from decimal import Decimal, localcontext
from fractions import Fraction as Q

from r179 import feed


KEYS = ("price", "earned", "fee", "unexplained")


def _dec(q):
    return Decimal(q.numerator) / q.denominator


def _log(ratio):
    if ratio == 1:
        return Decimal(0)
    # Дополнительные знаки при делении почти равных стоимостей
    with localcontext() as ctx:
        ctx.prec += max(0, -_dec(abs(ratio - 1)).adjusted())
        return _dec(ratio).ln()


def _check(left, right):
    feed.require(
        isinstance(left, tuple) and isinstance(right, tuple)
        and len(left) == len(right) > 0,
        "Пустые или разные интервалы",
    )
    for a, b in zip(left, right, strict=True):
        feed.require(
            isinstance(a, feed.Period) and isinstance(b, feed.Period)
            and a.book != b.book and a.signal == b.signal and a.days and b.days
            and tuple(d.date for d in a.days) == tuple(d.date for d in b.days),
            "Несопоставимые счета или даты",
        )


def _book(periods):
    """От закрытия сигнала, не включая его дневной результат, до правой границы"""
    usd = dict.fromkeys(KEYS, Q(0))
    bp = dict.fromkeys(KEYS, Decimal(0))
    previous = periods[0].snap.opening
    feed.require(previous.nav > 0, "Начальная стоимость")
    for p in periods:
        feed.require(
            p.book == periods[0].book and previous == p.snap.opening
            and previous.date == p.signal,
            "Разрыв переноса счета",
        )
        for day in p.days:
            feed.require(
                day.date > previous.date and day.closing.nav > 0 and day.commission >= 0,
                "Дневной переход",
            )
            parts = (day.price, day.earned, -day.commission, day.unexplained)
            v = previous.nav
            g = day.closing.nav - v
            feed.require(sum(parts) == g, "Изменение NAV не сходится")
            scale = _log(Q(day.closing.nav, v)) / _dec(g) if g else 1 / _dec(v)
            for key, amount in zip(KEYS, parts, strict=True):
                usd[key] += amount
                bp[key] += 10000 * _dec(amount) * scale
            previous = day.closing
    return usd, bp


def attribution(left, right) -> dict:
    """Вычитаем вклады правой книги после нормировки внутри каждой книги"""
    _check(left, right)
    with localcontext() as ctx:
        ctx.prec = 70
        a, b = left[0].snap.opening, right[0].snap.opening
        x, y = left[-1].closing, right[-1].closing
        cash_l, logs_l = _book(left)
        cash_r, logs_r = _book(right)
        usd = {k: cash_l[k] - cash_r[k] for k in KEYS}
        bp = {k: logs_l[k] - logs_r[k] for k in KEYS}

        # Независимый контроль по четырем оценкам на концах
        change = (x.nav - a.nav) - (y.nav - b.nav)
        ratio = Q(x.nav * b.nav, a.nav * y.nav)
        growth = 10000 * _log(ratio)
        feed.require(sum(usd.values()) == change, "Сверка USD")
        feed.require(abs(sum(bp.values()) - growth) < Decimal("1e-45"), "Сверка роста")
        return dict(
            start=a.date, end=x.date, pair=f"{left[0].book}-{right[0].book}",
            phase=feed.phase(x.date),
            plan_close_3_days=sum(feed.phase(d.date) == "PLAN_CLOSE_3"
                                  for p in left for d in p.days),
            change_usd=feed.fmt(change), log_bp=feed.fmt(growth, 8),
            usd={k: feed.fmt(v) for k, v in usd.items()},
            bp={k: feed.fmt(v, 8) for k, v in bp.items()},
            largest_usd=max(KEYS, key=lambda k: abs(usd[k])),
            largest_bp=max(KEYS, key=lambda k: abs(bp[k])),
            sign_diff=((change > 0) - (change < 0)) != ((ratio > 1) - (ratio < 1)),
        )


def study() -> dict:
    paths = {book: [] for book in feed.BOOKS}
    for p in feed.cases():
        paths[p.book].append(p)
    for path in paths.values():
        feed.require(
            tuple(p.signal for p in path) == feed.SIGNALS
            and path[-1].closing.date == feed.END
            and sum(len(p.days) for p in path) == 252,
            "Календарь R67",
        )

    cases = []
    annual = {}
    for pair in feed.PAIRS:
        a, b = pair.split("-")
        annual[pair] = attribution(tuple(paths[a]), tuple(paths[b]))
        annual[pair]["different_signals"] = []
    for i, signal in enumerate(feed.SIGNALS):
        for pair in feed.PAIRS:
            a, b = pair.split("-")
            result = attribution((paths[a][i],), (paths[b][i],))
            cases.append(dict(pair=pair, signal=signal, result=result))
            if result["sign_diff"]:
                annual[pair]["different_signals"].append(signal)
    return dict(cases=cases, annual=annual)
