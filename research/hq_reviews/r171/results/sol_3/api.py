"""Денежное покрытие префиксов готовой второй очереди R171"""

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction as Q
from itertools import accumulate, pairwise

from r171 import feed

ADMITTED = ("BASE", "ROUTE")
CREDIT = (0, 25, 50, 75, 100)


@dataclass(frozen=True)
class PrefixFunds:
    due: Q
    required_receipts: tuple[Q, ...]

    def funded_length(self, credited):
        """Длина покрытого префикса, денежная диагностика"""
        feed.require(0 <= credited <= self.due, "STOP_CREDIT")
        return bisect_right(self.required_receipts, credited)


def prefix_funds(cash, due, tickets):
    """Минимальное зачисление по каждому непустому префиксу в заданном порядке"""
    tickets = tuple(tickets)
    feed.require(cash >= 0 and due >= 0 and all(p > 0 for p in tickets), "STOP_CASH_INPUT")
    return PrefixFunds(
        due=due,
        required_receipts=tuple(
            max(feed.ZERO, (1 + feed.F) * total - cash)
            for total in accumulate(tickets)
        ),
    )


def second_funds(book):
    """Касса на границе платежей до зачисления и утвержденная вторая очередь"""
    route = book["route"]
    feed.require(route["status"] in ADMITTED, "STOP_PLAN")
    base, change = feed.parts(book, 1)
    first = feed.previous.partial(book, base)
    order = route["legs"][1]["order"]
    positive = {i for i, size in enumerate(change) if size > 0}
    feed.require(
        order is not None and len(order) == len(positive)
        and all(type(i) is int for i in order) and set(order) == positive,
        "STOP_ORDER",
    )
    tickets = tuple(change[i] for i in order)
    stage = prefix_funds(first["cash"], first["due"], tickets)

    nominal = sum(tickets, feed.ZERO)
    last = feed.previous.partial(book, book["d"])
    feed.require(
        nominal == book["P"] - book["U"]
        and first["due"] == last["due"] == (1 - feed.F) * book["S"]
        and last["fee"] == first["fee"] + feed.F * nominal
        and last["final_cash"] == first["cash"] + first["due"] - (1 + feed.F) * nominal >= 0,
        "STOP_FINAL_BALANCE",
    )
    return stage


def funds(rows):
    """Публичные счетчики, индивидуальные пороги остаются в памяти"""
    result = {
        key: dict(
            active=0, base=0, route=0, stop=0, unknown=0, staged=0,
            second_tickets=0, rises=0, started=dict.fromkeys(map(str, CREDIT), 0),
            finished=dict.fromkeys(map(str, CREDIT), 0),
            funded_tickets=dict.fromkeys(map(str, CREDIT), 0),
        )
        for key in feed.BOOKS
    }
    grid = tuple((str(pct), Q(pct, 100)) for pct in CREDIT)
    for row in rows:
        if not row["ready"]:
            continue
        for key in feed.BOOKS:
            book = row["books"][key]
            status = book["route"]["status"]
            group = result[key]
            group["active"] += 1
            group[status.lower()] += 1
            if status not in ADMITTED:
                continue
            stage = second_funds(book)
            tickets = len(stage.required_receipts)
            if not tickets:
                continue
            group["staged"] += 1
            group["second_tickets"] += tickets
            group["rises"] += sum(a < b for a, b in pairwise(stage.required_receipts))
            for pct, share in grid:
                covered = stage.funded_length(share * stage.due)
                group["started"][pct] += covered > 0
                group["finished"][pct] += covered == tickets
                group["funded_tickets"][pct] += covered
    return result
