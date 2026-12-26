"""Авторская сверка по 59 строкам и направленным границам логарифмов"""
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from functools import lru_cache
from itertools import product
import json
from math import ceil, floor
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inputs import ASTRA, HERE, HQ, PREV, SIGNAL, checked, digest, index, rows


def verify(ok, reason):
    if not ok:
        raise ValueError(f"STOP {reason}")


def charges(data, losses):
    keys = ("model", "signal", "security_id")
    positions = index([r for r in rows(data[HQ+"r38/results/sol_1/output/issues.csv"])
                       if r["case"] == "BEFORE" and r["signal"] == SIGNAL], *keys)
    orders = index(rows(data[HQ+"r39/inputs/decision.csv"]), *keys)
    verify(positions.keys() == orders.keys() and len(orders) == 59, "order keys")
    nav = {}
    books = index(rows(data[ASTRA+"books.csv"]), "portfolio")
    limits = index(rows(data[PREV+"inputs/limits.csv"]), "model", "signal", "price")
    for p, n, nz in (("H", 20, 13), ("B", 19, 14), ("M", 20, 14)):
        trades = [(int(r["cash_limited_signed"]), Q(positions[k]["mark_usd"]))
                  for k, r in orders.items() if k[:2] == (p, SIGNAL)]
        verify(len(trades) == n and sum(q != 0 for q, _ in trades) == nz, "counts")
        turnover = price_loss = fee_change = Q(0)
        for q, mark in trades:
            if not q:
                continue
            cents = floor(105*mark) if q > 0 else ceil(95*mark)
            change = Q(cents, 100)-mark
            turnover += abs(q)*mark
            price_loss += q*change
            fee_change += abs(q)*change*Q(3, 10000)
        control = losses[p,]
        mark_nav = Q(limits[p, SIGNAL, "MARK"]["full_nav_usd"])
        nav[p] = mark_nav + turnover*Q(3, 10000)
        verify(nav[p] == Q(books[p,]["nav_before_usd"]) == Q(control["nav_before_usd"])
               and turnover == Q(control["turnover_usd"]) and turnover/1000 == Q(control["cap_usd"])
               and turnover*Q(3, 10000) == Q(control["mark_fee_usd"])
               and price_loss+fee_change == Q(control["limit_loss_usd"])
               and mark_nav-price_loss-fee_change == Q(limits[p, SIGNAL, "LIMIT"]["full_nav_usd"]),
               "costs "+p)
    return nav


@lru_cache(maxsize=None)
def log_bounds(q):
    # Соседи охватывают деление, еще по одному соседу на округление ln
    verify(q > 0, "positive domain")
    with localcontext() as ctx:
        ctx.prec = 70
        z = D(q.numerator)/D(q.denominator)
        return Q(z.next_minus().ln().next_minus()), Q(z.next_plus().ln().next_plus())


def difference(a, b, x, nav):
    error = Q(1, 10**36)
    low = sum(log_bounds(g-error-x/(nav-error))[0] for g in a) - sum(log_bounds(g+error)[1] for g in b)
    high = sum(log_bounds(g+error-x/(nav+error))[1] for g in a) - sum(log_bounds(g-error)[0] for g in b)
    verify(low <= high and (low > 0 or high < 0), "ambiguous sign")
    return 1 if low > 0 else -1


def check(root, out):
    _, data = checked(root)
    result = json.loads((out/"result.json").read_bytes())
    verify(result["status"] == "PASS" and result["submission"] == "STOP"
           and result["realized"] == "UNKNOWN", "scope")
    for name, pin in result["output_sha256"].items():
        verify(digest((out/name).read_bytes()) == pin, "hash "+name)

    def table(name, *keys):
        return index(rows((out/name).read_bytes()), *keys)

    losses = table("losses.csv", "portfolio")
    nav = charges(data, losses)
    groups = {}
    for r in rows(data[ASTRA+"scenarios.csv"]):
        k = r["interpolation"], r["forecast"], r["portfolio"]
        groups.setdefault(k, []).append(Q(r["multiplier"]))
    verify(len(groups) == 12 and all(len(v) == 60 for v in groups.values()), "720 scenarios")
    fields = ("interpolation", "forecast", "pair")
    roots = table("breakeven.csv", *fields)
    proof = table("proof.csv", *fields, "point")
    verify(len(roots) == 12 and len(proof) == 60, "row counts")
    for k in product(("once", "separate"), "HB", ("B-H", "B-M", "H-M")):
        row = roots[k]
        left, right = k[2].split("-")
        a, b = groups[*k[:2], left], groups[*k[:2], right]
        cost = losses[left,]
        low, high = Q(row["lower_usd"]), Q(row["upper_usd"])
        verify(row["status"] == "PASS" and 0 <= low < high < Q(cost["limit_loss_usd"])
               and high-low <= Q("0.000001"), "interval")
        for point, x in (("zero", Q(0)), ("lower", low), ("upper", high),
                         ("cap", Q(cost["cap_usd"])), ("limit", Q(cost["limit_loss_usd"]))):
            w = proof[*k, point]
            actual = difference(a, b, x, nav[left])
            expected = {"lower": 1, "upper": -1}.get(point)
            if expected is None:
                expected = int(row["sign_"+point])
            gap_lo, gap_hi = Q(w["gap_lower"]), Q(w["gap_upper"])
            verify(expected == actual == int(w["sign"]) == int(w["min_sign"]) == int(w["max_sign"])
                   and Q(w["loss_usd"]) == x and w["rounding"] == "PASS"
                   and gap_lo <= gap_hi and gap_lo*actual > 0 and gap_hi*actual > 0, f"{k} {point}")
    print("PASS 59 changes, 3 books, 720 multipliers, 12 brackets, 60 log enclosures")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
