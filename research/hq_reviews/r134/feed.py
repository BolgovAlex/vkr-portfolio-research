"""Сигнал до исхода. Только сохраненные решения разработки США"""

from math import fsum, isclose
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r132 import feed as archive
from r131.results.sol_2.api import advance, align
from r131.feed import FIELDS, LEVELS

BOOKS = archive.BOOKS
DAYS = archive.DAYS
END = archive.END
FEE = archive.FEE
STRICT_END = "2019-06-28"
historical = archive.historical
scenarios = archive.scenarios


def check(a, b, day, book, field):
    if not isclose(a, b, abs_tol=1e-10, rel_tol=1e-11):
        raise ValueError(f"{day} {book} {field}")


def snapshot(job, orders, nodes, states):
    day = job["day"]
    books = {}
    for book in BOOKS:
        item = orders[book]
        nav, positions = states[book]
        c, e = align(job, positions)
        check(nav, item["nav"], day, book, "nav")
        check(e, item["exit"], day, book, "exit")
        x = item["x"]
        turnover = e + fsum(abs(a - b) for a, b in zip(x, c, strict=True))
        check(turnover, item["turnover"], day, book, "turnover")
        check(FEE * turnover, item["fee"], day, book, "fee")
        books[book] = dict(item, c=tuple(c), e=e)
    return dict(job=job, books=books, nodes=nodes)


def events(root, *, with_close=False, through=DAYS[-1]):
    last = DAYS.index(through)
    states = {b: (100000.0, {}) for b in BOOKS}
    limit = archive.CALENDAR[last + 1] if with_close else through
    tape = iter(archive.outcomes(root, through=limit)) if last or with_close else None
    signals = archive.records(root, through=through)
    for day, record in zip(DAYS[: last + 1], signals, strict=True):
        job, orders, nodes = record
        if day != job["day"]:
            raise ValueError("Нарушена последовательность")
        yield "signal", snapshot(job, orders, nodes, states)
        if day == through and not with_close:
            return
        outcome = next(tape, None)
        if not outcome or (outcome["start"], outcome["day"]) != (day, job["end"]):
            raise ValueError(f"{day} календарь закрытия")
        actual = archive.actual(job, outcome)
        closed = {}
        for book in BOOKS:
            nav, positions = states[book]
            result = advance(job, nav, positions, orders[book]["x"], actual)
            states[book] = (result["nav"], result["positions"])
            closed[book] = {
                k: result[k] for k in ("nav", "multiplier", "missing_weight")
            }
        if with_close:
            yield "close", dict(day=day, end=job["end"], actual=actual, books=closed)


def signals(root, *, through=DAYS[-1]):
    for _, row in events(root, through=through):
        yield row
