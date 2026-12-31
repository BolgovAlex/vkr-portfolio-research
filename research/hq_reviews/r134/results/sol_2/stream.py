"""Последовательное закрытие сигнала с проверкой границ и непрерывности"""

from dataclasses import dataclass

from r134 import feed
from r134.results.sol_2.api import Closed, Effects, Refusal, close, decision, decompose, require


PAIRS = (("B", "H"), ("H", "M"), ("H", "E"))
FAILURES = (ValueError, KeyError, TypeError, ArithmeticError, OSError)


@dataclass(frozen=True)
class Month:
    day: str
    end: str
    ready: bool
    books: dict[str, Closed]
    effects: dict[tuple[str, str], Effects]


def _event(source, tag):
    event = next(source, None)
    if event is None:
        raise Refusal("EVENT_MISSING", "UNKNOWN")
    require(event[0] == tag, "EVENT_SEQUENCE")
    return event[1]


def collect(events, grid, *, strict_end, fee_rate):
    """На сигнале вычислить q и тариф до запросов соответствующего закрытия"""
    source = iter(events)
    months, issue = [], None
    scope = dict(signals=0, ready=0, strict_signals=0, strict_ready=0, evaluated=0)
    previous = {b: (100_000.0, "STRICT") for b in feed.BOOKS}
    day, end, stage, b = None, None, "SIGNAL", None
    try:
        for day, end in grid:
            stage, b = "SIGNAL", None
            s = _event(source, "signal")
            job = s["job"]
            require((job["day"], job["end"]) == (day, end), "SIGNAL_GRID")
            keys, ready = job["keys"], job["ready"]
            require(len(set(keys)) == len(keys) and type(ready) is bool and ready == bool(keys), "SIGNAL_ADMISSION")
            require(set(s["books"]) == set(feed.BOOKS), "SIGNAL_BOOKS")
            strict = end <= strict_end
            scope["signals"] += 1
            scope["ready"] += int(ready)
            scope["strict_signals"] += int(strict)
            scope["strict_ready"] += int(strict and ready)

            stage = "DECISION"
            frozen = {}
            for b in feed.BOOKS:
                frozen[b] = decision(s["books"][b], len(keys), fee_rate, previous[b])

            stage, b = "OUTCOME", None
            z = _event(source, "close")
            require((z["day"], z["end"]) == (day, end) and len(z["actual"]) == len(keys), "OUTCOME_GRID")
            require(set(z["books"]) == set(feed.BOOKS), "OUTCOME_BOOKS")
            stage = "BOOK_CLOSE"
            closed = {}
            for b in feed.BOOKS:
                closed[b] = close(frozen[b], z["actual"], z["books"][b], strict=strict)

            stage, b = "PAIR", None
            effects = {(left, right): decompose(closed[left], closed[right]) for left, right in PAIRS}
            months.append(Month(day, end, ready, closed, effects))
            scope["evaluated"] += int(strict)
            previous = {b: (book.nav_end, "FLAT" if frozen[b].prior == "FLAT" or book.substituted else "STRICT")
                        for b, book in closed.items()}
        stage, b = "GRID", None
        require(next(source, None) is None, "EVENT_BEYOND_GRID")
    except FAILURES as error:
        issue = dict(day=day, end=end, stage=stage, book=b, status=getattr(error, "status", "STOP"),
                     reason=getattr(error, "reason", type(error).__name__))
    return months, scope, issue


def read(root):
    grid = tuple(zip(feed.DAYS, (*feed.DAYS[1:], feed.END), strict=True))
    return collect(feed.events(root, with_close=True), grid, strict_end=feed.STRICT_END, fee_rate=feed.FEE)
