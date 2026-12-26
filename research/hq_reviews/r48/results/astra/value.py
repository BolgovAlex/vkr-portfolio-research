"""Оценка на 03.02 после определения количества акций"""

from dataclasses import dataclass

from sizing import Plan, check, micro, read, size_all


@dataclass
class Book:
    plan: Plan
    base: int
    commissions: tuple[int, ...]
    offsets: list[int]
    corners: list[int]


def value_books(root, pins):
    plans = size_all(root, pins)
    closes = {(r["model"], r["security_id"]): int(r["close_cents"])
              for r in read(root, pins, "valuation")}
    base = {r["book"]: micro(r["archive_nav_usd"]) for r in read(root, pins, "expected_daily")
            if r["date"] == "2020-02-03"}
    check(len(closes) == 20 and len(base) == 3, "valuation keys")
    result = {}
    for (m, payout), plan in plans.items():
        fees = tuple(3 * closes[m, s] for s, _, _ in plan.orders)
        offsets = {c.sizes: base[m] + sum((q - n) * fee for (_, q, _), n, fee in
                                         zip(plan.orders, c.sizes, fees, strict=True))
                   for c in plan.cells}
        result[m, payout] = Book(plan, base[m], fees, [offsets[c.sizes] for c in plan.cells],
                                 [offsets[sizes] - x for x, sizes in plan.corners])
    return result


def continuous(a, b, shared=True):
    from geometry import scan
    x, y = a.plan.weights, b.plan.weights
    if not shared:
        x, y = (sum(x), 0), (0, sum(y))
    return scan(x, y, a.plan.cells, b.plan.cells, a.offsets, b.offsets, thresholds=shared)


def at(book, coefficients):
    from bisect import bisect_left
    check(len(coefficients) == 14 and all(0 <= z <= 1 for z in coefficients), "shock")
    x = sum(w * z for w, z in zip(book.plan.weights, coefficients, strict=True))
    idx = bisect_left([cell.hi for cell in book.plan.cells], x)
    return x, idx, book.offsets[idx] - x
