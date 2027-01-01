"""Допуск к выбору бумаг и календарная опора сравнения на входах R133"""

from collections import Counter
from itertools import groupby

from r181 import feed


REASONS = ("READY", "J16_ONLY", "B_ONLY", "BOTH")


def _reason(basket, training):
    if basket:
        return "READY" if training else "B_ONLY"
    return "J16_ONLY" if training else "BOTH"


def admission(s) -> dict:
    """Только размер до отбора B и прошлые наблюдения на сигнале"""
    size, common, good = (s[k] for k in ("size", "common", "good"))
    feed.require(
        all(type(x) is int for x in (size, common, good))
        and 0 <= size <= 16 and 0 <= common <= 60 and 0 <= good <= 60,
        "Размер корзины или история",
    )
    basket = size >= 8 and common >= 36
    training = good >= 36
    return dict(ready=basket and training, basket_ok=basket, training_ok=training,
                reason=_reason(basket, training))


def _verified(s):
    result = admission(s)
    feed.require(
        result["ready"] is s["ready"] and result["reason"] == s["reason"]
        and s["empty"] is (s["size"] == 0)
        and s["small"] is (s["size"] < 8)
        and s["short"] is (s["size"] > 0 and s["common"] < 36)
        and s["training"] is (not result["training_ok"])
        and s["eligible"] == (s["size"] if result["ready"] else 0),
        "Несогласованный допуск R133",
    )
    return result


def _coverage(rows, days, windows):
    # Промежутки с отказом остаются на общей оси календаря
    profile = feed.profile(rows, days)
    full = sum(w <= days for w in windows)
    none = sum(w.isdisjoint(days) for w in windows)
    profile["windows12"] = dict(total=len(windows), all=full, none=none,
                                mixed=len(windows) - full - none)
    return profile


def _losses(units, basket_fail, training_fail):
    """Нарушения двух условий внутри одного окна могут быть в разные месяцы"""
    counts = dict.fromkeys(REASONS, 0)
    shared = basket_fail & training_fail
    same_month = 0
    for u in units:
        counts[_reason(u.isdisjoint(basket_fail), u.isdisjoint(training_fail))] += 1
        same_month += not u.isdisjoint(shared)
    return dict(total=len(units), **counts, same_month=same_month,
                separate_only=counts["BOTH"] - same_month)


def _runs(signals):
    def example(s):
        return {k: s[k] for k in ("day", "size", "common", "good")}

    out = []
    for reason, group in groupby(signals, key=lambda s: s["reason"]):
        span = list(group)
        out.append(dict(reason=reason, count=len(span),
                        first=example(span[0]), last=example(span[-1])))
    return out


def _phases(rows, scope, ready):
    """Фазы сопоставляются после фиксации допуска, каждая дата имеет один голос"""
    selected = [r for r in rows if r["day"] in scope]
    prior = {b: {r["day"] for r in selected if r["signal"]["books"][b]["prior"] == "STRICT"}
             for b in feed.BOOKS}
    after = {b: {r["day"] for r in selected if r["after"][b]["phase"] == "STRICT"}
             for b in feed.BOOKS}
    books = {b: dict(strict_in=len(prior[b]), strict_out=len(after[b])) for b in feed.BOOKS}
    groups = {}
    for g in feed.GROUPS:
        start = set.intersection(*(prior[b] for b in g))
        end = set.intersection(*(after[b] for b in g))
        feed.require(end <= start, "Возврат к STRICT")
        groups[g] = dict(
            strict_in=len(start), strict_out=len(end),
            ready_strict_in=feed.profile(rows, start & ready),
            ready_strict_out=feed.profile(rows, end & ready),
            lost_strict_signals=sorted(start - end),
        )
    return dict(signals=len(scope), ready=len(scope & ready), books=books, groups=groups)


def study() -> dict:
    rows = feed.cases()
    signals = [r["signal"] for r in rows]
    decisions = {s["day"]: _verified(s) for s in signals}
    dates = list(decisions)
    days = set(dates)
    feed.require(dates == [r["day"] for r in rows], "Календарь решений")
    basket = {d for d in dates if not decisions[d]["basket_ok"]}
    training = {d for d in dates if not decisions[d]["training_ok"]}
    ready = days - (basket | training)
    small = {s["day"] for s in signals if s["small"]}
    empty = {s["day"] for s in signals if s["empty"]}
    common_below = {s["day"] for s in signals if s["common"] < 36}
    short = common_below - empty
    parts = dict(empty=empty, below_eight=small, nonempty_small=small - empty,
                 common_below_36=common_below, nonempty_short=short,
                 small_and_nonempty_short=small & short)
    basket_flags = {k: dict(count=len(v), also_training_failed=len(v & training))
                    for k, v in parts.items()}

    years = {}
    for r in rows:
        years.setdefault(r["end"][:4], set()).add(r["day"])
    by_year = {}
    for year, keys in years.items():
        counts = Counter(decisions[d]["reason"] for d in keys)
        by_year[year] = {k: counts[k] for k in REASONS}
    windows = [set(dates[i:i + 12]) for i in range(len(dates) - 11)]
    units = dict(signals=[{d} for d in dates], years=list(years.values()), windows12=windows)
    losses = {name: _losses(groups, basket, training) for name, groups in units.items()}

    masks = dict(
        observed=ready,
        without_basket=days - training,
        without_training=days - basket,
        without_min_size=days - common_below - training,
        without_common=days - small - training,
        without_both=days,
    )
    coverage = {k: _coverage(rows, mask, windows) for k, mask in masks.items()}
    nominal = {r["day"] for r in rows if r["nominal"]}
    return dict(
        by_year=by_year, runs=_runs(signals), basket_flags=basket_flags,
        cash=feed.profile(rows, days - ready), losses=losses, coverage=coverage,
        phases=dict(all=_phases(rows, days, ready), nominal=_phases(rows, nominal, ready)),
    )
