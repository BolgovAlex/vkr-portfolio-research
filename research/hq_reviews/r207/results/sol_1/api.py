"""Полный объем по трем задержкам и граница целых USD"""

from collections import Counter, defaultdict
from fractions import Fraction

from r207 import feed


USD2 = 200
STATUSES = (feed.PASS, feed.FAIL, feed.UNKNOWN)


def _first_dollar_for(shares, mid2):
    return (shares * mid2 + USD2 - 1) // USD2


def _dollar_range(profiles):
    """Общая граница для целых USD при положительном размере на каждом сигнале"""
    first_positive = max(_first_dollar_for(1, mid2) for mid2, _, _ in profiles)
    first_grid_exit = min(_first_dollar_for(feed.LIMIT + 1, mid2) for mid2, _, _ in profiles)
    sure_exit = min(_first_dollar_for(sure + 1, mid2) for mid2, sure, _ in profiles)
    possible_exit = min(_first_dollar_for(possible + 1, mid2) for mid2, _, possible in profiles)

    def cut(exit_at):
        ceiling = min(exit_at, first_grid_exit) - 1
        first_excluded = max(exit_at, first_positive)
        return {
            "max_usd": ceiling if ceiling >= first_positive else None,
            "first_excluded_usd": first_excluded if first_excluded < first_grid_exit else None,
        }

    return {
        "first_positive_usd": first_positive,
        "max_grid_usd": first_grid_exit - 1 if first_positive < first_grid_exit else None,
        "sure": cut(sure_exit),
        "possible": cut(possible_exit),
    }


def capacity(c):
    """Границы максимального размера после прихода, отдельно от целевого N"""
    n, mid2 = c["shares"], c["mid2"]
    feed.require(
        type(n) is int and 0 < n <= feed.LIMIT and type(mid2) is int and mid2 > 0,
        "размер или середина",
    )
    d, safe = c["d"], c["safe"]
    feed.require(
        type(d) is int and d == {"BUY": 1, "SELL": -1}.get(c["side"])
        and type(safe) is int and safe > 0
        and 10_000 * d * (2 * safe - mid2) + 2 * feed.FEE * safe <= feed.BUDGET * mid2,
        "ценовой бюджет",
    )
    if "nominal2" in c:
        feed.require(c["nominal2"] == n * mid2, "номинал сигнала")
    if c.get("dollars") is not None:
        dollars = c["dollars"]
        feed.require(type(dollars) is int and n == USD2 * dollars // mid2, "сумма сигнала")
    arrivals = c["arrivals"]
    feed.combine(c, arrivals)
    ranges = {}
    for row in arrivals:
        feed.require(all(type(row[k]) is int for k in ("q0", "lo", "visible_hi", "hi")), "целые количества")
        ranges[row["delay_ms"]] = feed.quantity(feed.LIMIT, row)

    sure = min(row["lo"] for row in ranges.values())
    possible = min(row["hi"] for row in ranges.values())
    lo, hi = min(n, sure), min(n, possible)
    return {
        "shares": n, "nominal2": n * mid2, "lo": lo, "hi": hi,
        "sure": sure, "possible": possible, "sure2": sure * mid2, "possible2": possible * mid2,
        "censored": possible == feed.LIMIT, "sure_at_limit": sure == feed.LIMIT,
        "status": feed.order_status(n, lo, hi), "cut_min": n - lo,
        "sure_delays": [d for d, row in ranges.items() if row["lo"] == sure],
        "possible_delays": [d for d, row in ranges.items() if row["hi"] == possible],
        "dollar": _dollar_range([(mid2, sure, possible)]),
    }


def _min_median(rows, field):
    values = sorted(row[field] for row in rows)
    n = len(values)
    middle = Fraction(values[(n - 1) // 2] + values[n // 2], 2)
    return {"minimum": values[0], "median": middle.numerator if middle.denominator == 1 else str(middle)}


def _signals(rows):
    measures = {key: _min_median(rows, key) for key in ("sure", "possible", "sure2", "possible2")}
    first_cut = measures["sure"]["minimum"] + 1
    first_fail = measures["possible"]["minimum"] + 1
    return dict(
        measures, n=len(rows),
        censored=sum(row["censored"] for row in rows),
        first_share_not_sure=first_cut if first_cut <= feed.LIMIT else None,
        first_share_impossible=first_fail if first_fail <= feed.LIMIT else None,
        dollar=_dollar_range([(r["mid2"], r["sure"], r["possible"]) for r in rows]),
    )


def _orders(rows):
    counts = Counter(row["status"] for row in rows)
    return dict(
        n=len(rows), status={k: counts[k] for k in STATUSES},
        cut_orders=sum(row["cut_min"] > 0 for row in rows),
    )


def _by_mode(rows):
    return {mode: _orders([row for row in rows if row["mode"] == mode]) for mode in feed.MODES}


def study():
    """Один набор приходов для каждого сигнала и пять размеров на сигнале"""
    cases, by_signal = {}, {}
    for c in feed.cases():
        result = capacity(c)
        key = c["id"]
        feed.require(key not in cases, "повтор задачи")
        cases[key] = dict(result, **{k: c[k] for k in ("signal_id", "symbol", "side", "mode", "mid2")})
        profile = {k: result[k] for k in ("sure", "possible", "sure2", "possible2", "censored", "sure_at_limit")}
        profile.update({k: c[k] for k in ("symbol", "side", "mid2")})
        previous = by_signal.setdefault(c["signal_id"], profile)
        feed.require(previous == profile, "разная емкость на одном сигнале")

    feed.require(len(cases) == 360 and len(by_signal) == 72, "панель")
    groups = defaultdict(list)
    for row in by_signal.values():
        groups[row["symbol"], row["side"]].append(row)
    by_symbol_side = {}
    all_rows = tuple(cases.values())
    for name in feed.SYMBOLS:
        by_symbol_side[name] = {}
        for side in ("BUY", "SELL"):
            rows = groups[name, side]
            feed.require(len(rows) == 12, "сигналы бумаги и стороны")
            by_symbol_side[name][side] = _signals(rows)
    return {
        "cases": cases,
        "summary": {
            "signals": len(by_signal),
            "censored": sum(row["censored"] for row in by_signal.values()),
            "sure_at_limit": sum(row["sure_at_limit"] for row in by_signal.values()),
            "overall": _orders(all_rows),
            "by_mode": _by_mode(all_rows),
            "by_symbol": {name: _by_mode([r for r in all_rows if r["symbol"] == name]) for name in feed.SYMBOLS},
            "by_symbol_side": by_symbol_side,
        },
    }
