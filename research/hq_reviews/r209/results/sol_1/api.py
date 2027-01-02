"""Достижимость потери знака при неизменных пакетах R209"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r209 import feed


@dataclass(frozen=True)
class _Trade:
    key: str
    group: dict
    due: str
    gain: int
    leader_cost: int
    other_cost: int
    charges: tuple
    individual_cap: int

    def rate(self, steps):
        return Fraction(10_000 * steps, self.group["p"])


def _inputs(c, books):
    if any(not c["signals"][book] for book in books):
        return None
    signals = tuple(
        (book, row["signal"], row["slack"])
        for book in books
        for row in c["signals"][book]
    )
    if any(day is None or slack is None for _, day, slack in signals):
        return None
    slacks = [slack for _, _, slack in signals]
    feed.require(all(type(slack) is int and slack >= 0 for slack in slacks), "резерв")

    trades = []
    for key, g in sorted(c["groups"].items()):
        due = feed.due(g)
        if due is None or g["date"] is None or g["p"] is None or g["cap"] is None:
            return None
        feed.require(due >= g["date"], "зачисление до исполнения")
        feed.ticks(g, 0)
        costs = {book: feed.unit(g) * g["qty"].get(book, 0) for book in books}
        charges = tuple(
            (i, costs[book])
            for i, (book, day, _) in enumerate(signals)
            if costs[book] and due <= day
        )
        individual_cap = min([g["cap"]] + [slacks[i] // cost for i, cost in charges])
        trades.append(_Trade(
            key, g, due, c["direction"] * feed.coefficient(c, g),
            costs[books[0]], costs[books[1]], charges, individual_cap,
        ))
    return signals, slacks, trades


def _max_steps(trades, rate):
    return {t.key: n for t in trades if (n := feed.ticks(t.group, rate))}


def _margin(target, trades, steps):
    return target - sum(t.gain * steps.get(t.key, 0) for t in trades)


def _audit(signals, trades, steps):
    remaining = [slack for _, _, slack in signals]
    for trade in trades:
        for i, cost in trade.charges:
            remaining[i] -= cost * steps.get(trade.key, 0)

    min_slack, min_signal, first_short = {}, {}, {}
    for (book, day, _), slack in zip(signals, remaining, strict=True):
        if book not in min_slack or slack < min_slack[book]:
            min_slack[book], min_signal[book] = slack, day
        first_short.setdefault(book, None)
        if slack < 0 and first_short[book] is None:
            first_short[book] = day
    return dict(min_slack=min_slack, min_signal=min_signal, first_short=first_short)


def _fractional_gain(by_efficiency, rate, slacks, leader_count):
    """Точный максимум непрерывной задачи только с совокупными лимитами лидера"""
    remaining = slacks.copy()
    gain = Fraction(0)
    for trade in by_efficiency:
        indices = tuple(i for i, _ in trade.charges if i < leader_count)
        cap = min(trade.individual_cap, feed.ticks(trade.group, rate))
        spend = min([cap * trade.leader_cost] + [remaining[i] for i in indices])
        gain += Fraction(spend * trade.gain, trade.leader_cost)
        for i in indices:
            remaining[i] -= spend
    return gain.numerator // gain.denominator


def _fill(order, rate, slacks, target):
    remaining = slacks.copy()
    steps = {}
    for trade in order:
        needed = (target + trade.gain - 1) // trade.gain
        bound = min(needed, feed.ticks(trade.group, rate))
        n = min([bound] + [remaining[i] // cost for i, cost in trade.charges])
        if n:
            steps[trade.key] = n
            target -= n * trade.gain
            if target <= 0:
                return steps
            for i, cost in trade.charges:
                remaining[i] -= n * cost
    return {}


def _search(rates, first, slacks, target, by_late, by_efficiency):
    """Ищет верхнюю границу. Неудача подбора не повышает доказанную нижнюю"""
    candidates = {trade.key: trade for trade in by_late}
    best_rate, best_steps = None, {}
    tried = set()

    def probe(index):
        nonlocal best_rate, best_steps
        if index in tried:
            return
        tried.add(index)
        rate = rates[index]
        steps = _fill(by_late, rate, slacks, target) or _fill(
            by_efficiency, rate, slacks, target,
        )
        if steps:
            actual = max(candidates[key].rate(n) for key, n in steps.items())
            if best_rate is None or actual < best_rate:
                best_rate, best_steps = actual, steps

    probe(first)
    if best_rate == rates[first]:
        return best_rate, best_steps
    ten_index = bisect_right(rates, 10) - 1
    if ten_index > first:
        probe(ten_index)
    if best_rate is None:
        probe(len(rates) - 1)
    if best_rate is not None:
        lo = first + 1
        while lo < (hi := bisect_left(rates, best_rate)):
            mid = (lo + hi) // 2
            old = best_rate
            probe(mid)
            if best_rate == old:
                lo = mid + 1
    return best_rate, best_steps


def witness(c):
    """Свидетель и границы ставки в б.п. от цены записанной сделки"""
    books = (c["left"], c["right"])
    result = dict(
        id=c["id"], status="UNKNOWN", lower_bp=None, upper_bp=None, steps={},
        margin=None, min_slack=dict.fromkeys(books), min_signal=dict.fromkeys(books),
        price_only=None, cap_margin_lower=None, at_10={"status": "UNKNOWN"},
    )
    delta, direction = c["delta"], c["direction"]
    if delta is None or direction is None:
        return dict(result, reason="MISSING_INPUT")
    feed.require(direction == (delta > 0) - (delta < 0), "знак")
    if not direction:
        return dict(result, reason="NO_INITIAL_SIGN")
    if direction < 0:
        books = books[::-1]
    try:
        prepared = _inputs(c, books)
    except KeyError:
        prepared = None
    if prepared is None:
        return dict(result, reason="MISSING_INPUT")

    signals, slacks, trades = prepared
    target = abs(delta)
    good = [trade for trade in trades if trade.gain > 0 and trade.group["cap"]]
    rates = sorted({Fraction(0)} | {
        trade.rate(n) for trade in good for n in range(1, trade.group["cap"] + 1)
    })
    by_efficiency = sorted(
        good, key=lambda trade: (Fraction(trade.gain, trade.leader_cost), trade.due), reverse=True,
    )

    def cash_gain(rate):
        return _fractional_gain(by_efficiency, rate, slacks, len(c["signals"][books[0]]))

    def price_gain(rate):
        return sum(t.gain * feed.ticks(t.group, rate) for t in good)

    price_index = bisect_left(rates, target, key=price_gain)
    cap_margin = target - cash_gain(rates[-1])
    result["cap_margin_lower"] = cap_margin
    price_fits = False
    if price_index < len(rates):
        price_rate = rates[price_index]
        price_steps = _max_steps(good, price_rate)
        price_audit = _audit(signals, trades, price_steps)
        result["price_only"] = dict(threshold_bp=str(price_rate), **price_audit)
        price_fits = all(day is None for day in price_audit["first_short"].values())

    upper, steps = None, {}
    if cap_margin > 0:
        result["status"] = "NO_CROSS"
    else:
        first = bisect_left(rates, target, lo=price_index, key=cash_gain)
        lower = rates[first]
        result["lower_bp"] = str(lower)
        if price_fits:
            upper, steps = price_rate, price_steps
        else:
            by_late = sorted(good, key=lambda t: (t.other_cost == 0, t.due), reverse=True)
            upper, steps = _search(rates, first, slacks, target, by_late, by_efficiency)
        if upper is None:
            result["reason"] = "NO_WITNESS_FOUND"
        else:
            audit = _audit(signals, trades, steps)
            margin = _margin(target, good, steps)
            feed.require(margin <= 0 and upper >= lower, "свидетель знака")
            feed.require(min(audit["min_slack"].values()) >= 0, "свидетель кассы")
            result.update(
                status="EXACT" if upper == lower else "BOUNDED",
                upper_bp=str(upper), steps=steps, margin=margin,
                min_slack=audit["min_slack"], min_signal=audit["min_signal"],
            )

    price_margin = target - price_gain(10)
    cash_margin = target - cash_gain(10)
    cash_audit = _audit(signals, trades, _max_steps(trades, 10))
    at_10 = "UNKNOWN"
    if cash_margin > 0:
        at_10 = "NO_CROSS"
    elif upper is not None and upper <= 10:
        at_10 = "CROSS"
    result["at_10"] = dict(
        status=at_10, price_margin=price_margin, cash_margin_lower=cash_margin,
        all_cash="PASS" if min(cash_audit["min_slack"].values()) >= 0 else "FAIL",
        **cash_audit,
    )
    return result


def study():
    cases = {c["id"]: witness(c) for c in feed.cases()}
    counts = {status: sum(x["status"] == status for x in cases.values())
              for status in ("EXACT", "BOUNDED", "NO_CROSS", "UNKNOWN")}
    return dict(cases=cases, summary=dict(primary="B-H/ALL", status_counts=counts))
