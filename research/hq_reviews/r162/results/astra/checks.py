"""Проверки на той же панели без сохранения отдельных месяцев"""

from math import exp, fsum, isclose, log, log1p

from r162 import feed
from r162.results.astra.api import _sign


def limit(fee_bp, slip_bp, k):
    """Априорная оценка для разности логарифмов при сумме целевых долей до 80%"""
    f = fee_bp / 10000
    s = slip_bp / 10000
    return k * (log1p((1 + f) * s * 0.8 / (1 + f * 0.8)) - log1p(-s))


def _direct(rows, f, s, dates):
    # Один и тот же календарь применяется ко всем книгам
    use = set(dates)
    nav = {book: feed.START for book in feed.BOOKS}
    for t, row in enumerate(rows):
        rate = s if t in use else 0
        for book in nav:
            entry = row["books"][book]
            nav[book] *= entry["points"][f, rate]["A"] * entry["G"]
    for book in nav:
        total = fsum(feed.logs(rows, book, f, s, dates))
        feed.require(isclose(nav[book], feed.START * exp(total), rel_tol=1e-9),
                     "STOP накопление капитала")
    return nav


def _edge(rows, pair, f, s, k, side):
    dates = feed.calendar(rows, pair, f, s, k, side)
    nav = _direct(rows, f, s, dates)
    d = log(nav[pair[0]] / nav[pair[1]])
    base = feed.gap(rows, pair, f, s)
    changes = feed.effects(rows, pair, f, s)
    edge = fsum([base, *(changes[t] for t in dates)])
    feed.require(abs(d - edge) <= feed.EPS and _sign(d) == _sign(edge),
                 "STOP знак на общей истории")
    feed.require(abs(d - base) <= limit(f, s, k) + feed.EPS, "STOP априорная граница")
    return edge


def _verify_pair(rows, pair, f, s, answer):
    n = len(rows)
    sign = answer["base_sign"]
    side = "low" if sign >= 0 else "high"
    start = _edge(rows, pair, f, s, 0, side)
    feed.require(_sign(start) == sign, "STOP исходный знак")
    if not sign:
        feed.require(answer["lost"] is None and answer["reversed"] is None,
                     "STOP исходная ничья")
        return
    # Для недостижимости достаточно проверить самый широкий бюджет
    tests = {n}
    for key in ("lost", "reversed"):
        k = answer[key]
        if k is not None:
            feed.require(1 <= k <= n, "STOP бюджет")
            tests.update((k - 1, k))
    for k in sorted(tests):
        actual = sign * _sign(_edge(rows, pair, f, s, k, side))
        for key, event in (("lost", actual <= 0), ("reversed", actual < 0)):
            threshold = answer[key]
            feed.require(event == (threshold is not None and threshold <= k),
                         "STOP первый бюджет")


def verify(rows, result):
    for f, s in feed.GRID:
        cap = limit(f, s, 1)
        for row in rows:
            for book in feed.BOOKS:
                points = row["books"][book]["points"]
                z = log(points[f, s]["A"] / points[f, 0]["A"])
                feed.require(-cap - 1e-12 <= z <= 1e-12, "STOP граница месяца")
        for pair in feed.PAIRS:
            _verify_pair(rows, pair, f, s, result[f"{f}/{s}"][pair])
            for side in ("low", "high"):
                _edge(rows, pair, f, s, feed.K, side)
