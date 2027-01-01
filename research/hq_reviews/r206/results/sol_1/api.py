"""Точные границы оборота на сохраненных ответах"""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from r206 import feed


DEN = 10_000


@dataclass(frozen=True)
class _Front:
    id: str
    book: str
    start: int | None
    names: tuple
    points: tuple
    weight: int | None
    rejected: int | None


def _pareto(items):
    states = {0: (0, 0)}
    for index, (_, u, v) in enumerate(items):
        mask = 1 << index
        extended = states.copy()
        for cost, (weight, selected) in states.items():
            new_cost, new_weight = cost + u, weight + v
            previous = extended.get(new_cost)
            if previous is None or new_weight > previous[0]:
                extended[new_cost] = new_weight, selected | mask
        states = {}
        best = -1
        for cost, point in sorted(extended.items()):
            if point[0] > best:
                states[cost] = point
                best = point[0]
    return tuple((u, v, mask) for u, (v, mask) in states.items())


def _front(c):
    key, book, start = c["id"], c["book"], c.get("start")
    feed.require(start is None or (type(start) is int and start >= 0), "капитал")
    orders, fills = c.get("orders"), c.get("fills")
    unknown = _Front(key, book, start, (), (), None, None)
    if orders is None or fills is None:
        return unknown
    feed.require(fills.keys() <= orders.keys(), "состав ответов")
    if fills.keys() != orders.keys():
        return unknown

    items, rejected = [], 0
    for row in sorted(feed.lines(c), key=lambda r: r["security"]):
        if not {"q", "price", "fee", "sent", "m", "limit"} <= row.keys():
            return unknown
        if any(row[k] is None for k in ("q", "fee", "sent", "m", "limit")):
            return unknown
        if row["q"] and row["price"] is None:
            return unknown
        feed.require(
            all(type(row[k]) is int for k in ("sent", "m", "limit"))
            and row["sent"] != 0 and min(row["m"], row["limit"]) > 0,
            "заявка",
        )
        item = feed.item(row)
        if item is None:
            rejected += 1
        else:
            items.append((row["security"], item["u"], item["v"]))
    points = _pareto(items)
    weight = sum(v for _, _, v in items)
    feed.require(points[-1][1] == weight, "полный вес")
    return _Front(key, book, start, tuple(k for k, _, _ in items), points, weight, rejected)


def _selected(f, point):
    used, weight, mask = point
    return dict(
        used=used, compatible=weight,
        selected=[name for i, name in enumerate(f.names) if mask & (1 << i)],
    )


def _at(f, b):
    money = Fraction(b) * f.start / DEN
    index = bisect_right(f.points, money, key=lambda p: p[0]) - 1
    return f.points[index]


def _share(weight, compatible):
    return str(Fraction(compatible, weight)) if weight and compatible is not None else None


def _show(f):
    point = _selected(f, _at(f, feed.LIMIT_BP)) if f.points and f.start else None
    at_25 = dict(point, share=_share(f.weight, point["compatible"])) if point is not None else None
    return dict(
        status="PASS" if f.weight is not None else "UNKNOWN",
        weight=f.weight, rejected=f.rejected,
        points=[[u, v] for u, v, _ in f.points] if f.weight is not None else None,
        at_25=at_25,
    )


def frontier(c):
    """Недоминируемые точки расхода и оборота одного пакета"""
    return _show(_front(c))


def _unknown(weight):
    return dict(
        status="UNKNOWN", min_bp=None, min_integer_bp=None, weight=weight,
        compatible=None, compatible_before=None, share=None, share_before=None,
        delta_vs_25_bp=None, at_25=None, transitions=[], witness=None,
    )


def _inverse(fronts):
    feed.require(
        len({f.id for f in fronts}) == len(fronts) and len({f.book for f in fronts}) <= 1,
        "группа пакетов",
    )
    if any(f.weight is None for f in fronts):
        return _unknown(None)
    weight = sum(f.weight for f in fronts)
    if not weight or any(not f.start for f in fronts):
        return _unknown(weight)

    events = defaultdict(list)
    for f in fronts:
        before = 0
        for point in f.points:
            u, v, _ = point
            if v > before:
                events[Fraction(DEN * u, f.start)].append((f, point, before))
            before = v

    compatible = 0
    for threshold, jumps in sorted(events.items()):
        before = compatible
        compatible += sum(point[1] - old for _, point, old in jumps)
        if 20 * compatible >= 19 * weight:
            break
    else:
        raise ValueError("STOP граница не покрывает весь вес")

    at_25 = sum(_at(f, feed.LIMIT_BP)[1] for f in fronts)
    witness = {f.id: _selected(f, _at(f, threshold)) for f in fronts}
    feed.require(sum(p["compatible"] for p in witness.values()) == compatible, "свидетель порога")
    return dict(
        status="PASS", min_bp=str(threshold), min_integer_bp=feed.ceiling(threshold.numerator, threshold.denominator),
        weight=weight, compatible=compatible, compatible_before=before if threshold else None,
        share=_share(weight, compatible), share_before=_share(weight, before) if threshold else None,
        delta_vs_25_bp=str(threshold - feed.LIMIT_BP),
        at_25={
            "compatible": at_25, "weight": weight, "share": _share(weight, at_25),
            "meets_95": 20 * at_25 >= 19 * weight,
        },
        transitions=[
            dict(id=f.id, before=old if threshold else None, at=point[1], gain=point[1] - old, used=point[0])
            for f, point, old in sorted(jumps, key=lambda entry: entry[0].id)
        ],
        witness=witness,
    )


def inverse(group):
    """Минимальный единый бюджет NAV для 95% оборота одной книги"""
    return _inverse([_front(c) for c in group])


def _sensitivity(fronts, result):
    if not result["transitions"]:
        return None
    strongest = min(result["transitions"], key=lambda row: (-row["gain"], row["id"]))
    rest = _inverse([f for f in fronts if f.id != strongest["id"]])
    fields = ("status", "min_bp", "min_integer_bp", "weight", "compatible", "compatible_before", "share")
    change = str(Fraction(rest["min_bp"]) - Fraction(result["min_bp"])) if rest["min_bp"] is not None else None
    return dict(removed=strongest, change_bp=change, **{k: rest[k] for k in fields})


def _joint(books):
    if any(row["min_bp"] is None for row in books.values()):
        return dict(status="UNKNOWN", min_bp=None, min_integer_bp=None, meets_25=None, binding_books=[])
    threshold = max(Fraction(row["min_bp"]) for row in books.values())
    return dict(
        status="PASS", min_bp=str(threshold), min_integer_bp=feed.ceiling(threshold.numerator, threshold.denominator),
        delta_vs_25_bp=str(threshold - feed.LIMIT_BP), meets_25=threshold <= feed.LIMIT_BP,
        binding_books=[book for book, row in books.items() if Fraction(row["min_bp"]) == threshold],
    )


def study():
    """Открыть архивные ответы для ретроспективной границы"""
    cases, groups = {}, defaultdict(list)
    orders = 0
    for c in feed.cases():
        f = _front(c)
        feed.require(f.book in feed.BOOKS and f.id not in cases, "пакет")
        cases[f.id] = dict(_show(f), book=f.book, start=f.start, execution=c["execution"])
        groups[f.book].append(f)
        orders += len(c["orders"])

    books = {}
    for book in feed.BOOKS:
        result = _inverse(groups[book])
        books[book] = dict(result, without_largest_jump=_sensitivity(groups[book], result))
    return {"cases": cases, "summary": {"orders": orders, "by_book": books, "joint": _joint(books)}}
