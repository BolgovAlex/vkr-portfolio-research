"""R98. Общая арифметика цены и резерва для сохраненных записей"""

from fractions import Fraction as Q
from itertools import product

POINTS = (0, 1, 10, 25, 50, 100, 150, 200)
MAX = 200


def ticks(c, b):
    if c <= 0 or not 0 <= b <= MAX or isinstance(b, float):
        raise ValueError((c, b))
    return -(-c * Q(b) // 10000)


def extra(q, n):
    if not q or n < 0:
        raise ValueError((q, n))
    return abs(q) * n * (10003 if q > 0 else 9997)


def assessment(orders, packets, b):
    by_month = {i: [] for i in range(1, 13)}
    for row in orders:
        if row["status"] == "RECORDED":
            by_month[int(row["month"])].append(row)
    prior = 0
    for p in packets:
        i = int(p["month"])
        slack = (
            int(p["cash_micro"]) - int(p["reserve_micro"]) - prior if p["prior_status"] == "PASS" else None
        )
        buy = sell = conflicts = 0
        for row in by_month[i]:
            c, q, limit = map(int, (row["price_cents"], row["filled"], row["limit_cents"]))
            n = ticks(c, b)
            if q > 0:
                buy += extra(q, n)
                conflicts += int(c + n > limit)
            else:
                sell += extra(q, n)
                conflicts += int(c - n < limit or c <= n)
        yield dict(
            year=p["year"],
            model=p["model"],
            month=i,
            bp=b,
            prior_micro=prior,
            buy_extra_micro=buy,
            sell_extra_micro=sell,
            slack_micro=slack,
            cash_status="UNKNOWN" if slack is None else "PASS" if slack >= 0 else "FAIL",
            limit_conflicts=conflicts,
            limit_status="FAIL" if conflicts else "PASS",
        )
        prior += buy + sell


def domain(orders, packets):
    def passes(b):
        return all(
            r["cash_status"] == "PASS" and r["limit_status"] == "PASS"
            for r in assessment(orders, packets, b)
        )

    if not passes(0):
        first = next(
            r
            for r in assessment(orders, packets, 0)
            if r["cash_status"] != "PASS" or r["limit_status"] != "PASS"
        )
        return ("UNKNOWN" if first["cash_status"] == "UNKNOWN" else "EMPTY"), None
    if passes(MAX):
        return "FULL", Q(MAX)
    knots = {Q(0), Q(MAX)}
    for c in {int(r["price_cents"]) for r in orders if r["status"] == "RECORDED"}:
        knots.update(Q(10000 * k, c) for k in range(1, ticks(c, MAX)))
    grid = sorted(knots)
    lo, hi = 0, len(grid) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if passes(grid[mid]):
            lo = mid
        else:
            hi = mid
    return "BOUND", grid[lo]


def summarize(data):
    data["controls"], data["domain"] = [], []
    for y, m in product(sorted({r["year"] for r in data["years"]}), "HBM"):
        orders, packets = (
            [r for r in data[key] if (r["year"], r["model"]) == (y, m)] for key in ("orders", "packets")
        )
        for b in POINTS:
            data["controls"].extend(assessment(orders, packets, b))
        status, bp = domain(orders, packets)
        data["domain"].append(dict(year=y, model=m, status=status, last_bp=bp))
