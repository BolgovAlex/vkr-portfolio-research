"""Порог нехватки кассы на сохраненных сигналах R67"""

from bisect import bisect_left
from fractions import Fraction
from heapq import heapify, heappop, heappush
from itertools import accumulate
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r209 import feed


def _known(row, key):
    value = row[key]
    if value is None:
        raise KeyError(key)
    return value


def _integer(row, key):
    value = _known(row, key)
    feed.require(type(value) is int, "единицы входа")
    return value


def _schedule(data, book):
    signals = _known(_known(data, "signals"), book)
    dates = [_known(row, "signal") for row in signals]
    feed.require(bool(dates) and dates == sorted(set(dates)), "календарь книги")
    execution = {}
    for row, date in zip(signals, dates):
        execution[date] = _known(row, "execution")
        cash, reserve, slack = (_integer(row, key) for key in ("cash", "reserve", "slack"))
        feed.require(
            date < execution[date] and cash >= 0 and reserve >= 0 and cash - reserve == slack,
            "время исполнения или исходный резерв",
        )
    return signals, dates, execution


def _exposures(data, book, dates, execution):
    exposures = []
    for group in _known(data, "groups").values():
        qty = _known(group, "qty")
        if book not in qty:
            continue
        quantity = _integer(qty, book)
        d, p, cap = (_integer(group, key) for key in ("d", "p", "cap"))
        limits = _known(group, "limits")
        feed.require(
            quantity > 0 and p > 0 and cap >= 0 and d in (-1, 1)
            and cap == min(d * (_integer(limits, name) - p) for name in qty),
            "количество, цена или общий предел",
        )
        origin, executed = (_known(group, key) for key in ("signal", "date"))
        due = feed.due(group)
        if due is None:
            raise KeyError("due")
        feed.require(origin in execution and execution[origin] == executed and executed <= due,
                     "исполнение или зачисление вне календаря книги")
        first = bisect_left(dates, due)
        if first < len(dates) and cap:
            exposures.append((group, first, quantity * feed.unit(group)))
    return exposures


def _balances(signals, exposures, bp):
    buys = [0] * len(signals)
    sales = [0] * len(signals)
    for group, first, unit in exposures:
        steps = group["cap"] if bp is None else feed.ticks(group, bp)
        bucket = buys if group["d"] == 1 else sales
        bucket[first] += unit * steps
    return [
        {"slack": row["slack"] - buy - sale, "buy_extra": buy, "sale_extra": sale}
        for row, buy, sale in zip(signals, accumulate(buys), accumulate(sales))
    ]


def _level(dates, balances):
    min_index = min(range(len(dates)), key=lambda index: balances[index]["slack"])
    return {
        "min_slack": balances[min_index]["slack"],
        "min_signal": dates[min_index],
        "first_short": next((date for date, row in zip(dates, balances) if row["slack"] < 0), None),
    }


def _first_threshold(signals, exposures):
    slack = [row["slack"] for row in signals]
    initial_short = next((index for index, value in enumerate(slack) if value < 0), None)
    if initial_short is not None:
        return Fraction(0), initial_short, None, slack[initial_short]

    events = [(Fraction(10000, group["p"]), index, 1)
              for index, (group, _, _) in enumerate(exposures)]
    heapify(events)
    while events:
        rate = events[0][0]
        before = slack.copy()
        while events and events[0][0] == rate:
            _, index, step = heappop(events)
            group, first, unit = exposures[index]
            for signal_index in range(first, len(slack)):
                slack[signal_index] -= unit
            if step < group["cap"]:
                heappush(events, (Fraction(10000 * (step + 1), group["p"]), index, step + 1))

        short = next((index for index, value in enumerate(slack) if value < 0), None)
        if short is not None:
            return rate, short, before[short], slack[short]

    raise ValueError("STOP нет перехода к дефициту при отрицательном остатке на лимитах")


def _example(dates, balances, index):
    point = balances[index]
    buy, sale = point["buy_extra"], point["sale_extra"]
    total = buy + sale
    return {
        "signal": dates[index],
        **point,
        "buy_share": str(Fraction(buy, total)) if total else None,
        "sale_share": str(Fraction(sale, total)) if total else None,
    }


def funding(data, book):
    """Ищет первое строгое нарушение резерва по уже доступным проводкам"""
    feed.require(book in feed.BOOKS, "книга")
    result = {
        "status": "UNKNOWN",
        "threshold_bp": None,
        "signal": None,
        "slack_before": None,
        "slack_at": None,
        "levels": {str(bp): {"min_slack": None, "min_signal": None, "first_short": None}
                   for bp in feed.LEVELS},
        "signals": [],
        "limit": None,
        "example": None,
    }
    try:
        signals, dates, execution = _schedule(data, book)
    except KeyError:
        return result

    base = _balances(signals, (), 0)
    result["levels"]["0"] = _level(dates, base)
    result["signals"] = [
        {"signal": row["signal"], "execution": row["execution"], "cash": row["cash"],
         "reserve": row["reserve"], "slack": row["slack"],
         "phase": feed.EARLY if row["signal"] < feed.FIRST_SCENARIO else feed.LATE,
         "at_10_bp": None, "slack_at_limits": None}
        for row in signals
    ]
    try:
        exposures = _exposures(data, book, dates, execution)
    except KeyError:
        initial_short = result["levels"]["0"]["first_short"]
        if initial_short is not None:
            index = dates.index(initial_short)
            result.update(status="CROSS", threshold_bp="0", signal=initial_short,
                          slack_at=base[index]["slack"], example=_example(dates, base, index))
        return result

    at_10 = _balances(signals, exposures, 10)
    at_limits = _balances(signals, exposures, None)
    for row, at_ten, at_limit in zip(result["signals"], at_10, at_limits):
        row["at_10_bp"] = at_ten
        row["slack_at_limits"] = at_limit["slack"]
    for bp in feed.LEVELS:
        if bp != 0:
            levels = at_10 if bp == 10 else _balances(signals, exposures, bp)
            result["levels"][str(bp)] = _level(dates, levels)
    limit = _level(dates, at_limits)
    result["limit"] = limit

    if limit["first_short"] is None:
        index = dates.index(limit["min_signal"])
        result.update(status="NO_CROSS", example=_example(dates, at_limits, index))
        return result

    rate, index, before, after = _first_threshold(signals, exposures)
    exact = _balances(signals, exposures, rate)
    feed.require(exact[index]["slack"] == after, "сверка первой ставки")
    result.update(status="CROSS", threshold_bp=str(rate), signal=dates[index],
                  slack_before=before, slack_at=after, example=_example(dates, exact, index))
    return result


def study():
    data = feed.load()
    cases = {book: funding(data, book) for book in feed.BOOKS}
    summary = {
        "signals": sum(len(case["signals"]) for case in cases.values()),
        "at_10_bp": {book: case["levels"]["10"] for book, case in cases.items()},
        "thresholds": {
            book: {key: case[key] for key in ("status", "threshold_bp", "signal")}
            for book, case in cases.items()
        },
    }
    return {"cases": cases, "summary": summary}
