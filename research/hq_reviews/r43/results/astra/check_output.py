"""Авторская сверка напечатанных сертификатов без подбора глубин"""
from collections import Counter
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from itertools import combinations, permutations, product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source import ASTRA, HQ, PREV, checked, digest, rows


def verify(ok, reason):
    if not ok:
        raise ValueError(f"STOP {reason}")


def unique(records, *keys):
    result = {tuple(r[k] for k in keys): r for r in records}
    verify(len(result) == len(records), "duplicate key")
    return result


def edge(values, nav, loss, side):
    # При вычитании поправки деление округляем в противоположную сторону
    with localcontext() as ctx:
        ctx.prec = 90
        delta = D("1e-36")*side
        ctx.rounding = ROUND_CEILING if side < 0 else ROUND_FLOOR
        shift = loss/(nav+delta)
        ctx.rounding = ROUND_FLOOR if side < 0 else ROUND_CEILING
        p = D(1)
        log_sum = D(0)
        for g in values:
            x = g+delta-shift
            verify(x > 0, "domain")
            p *= x
            log_sum += x.ln().next_minus() if side < 0 else x.ln().next_plus()
        return p, log_sum


def verify_gap(row, series, books, left_loss, right_loss):
    a, b = row["higher"], row["lower"]
    with localcontext() as ctx:
        ctx.prec = 90
        for direction in (-1, 1):
            p, u = edge(series[a], D(books[a,]["nav_before_usd"]), left_loss, direction)
            q, v = edge(series[b], D(books[b,]["nav_before_usd"]), right_loss, -direction)
            ctx.rounding = ROUND_FLOOR if direction < 0 else ROUND_CEILING
            verify(row["sign"] == "POS" and u > v and
                   0 < D(row["product_gap_min"]) <= p-q <= D(row["product_gap_max"]), "strict gap")


def check(root, out):
    _, data = checked(root)
    result = json.loads((out/"result.json").read_bytes())
    for name, pin in result["output_sha256"].items():
        verify(digest((out/name).read_bytes()) == pin, "hash "+name)
    verify(result["submission"] == "STOP" and result["actual_depth"] == result["realized"] == "UNKNOWN", "scope")
    books = unique(rows(data[ASTRA+"books.csv"]), "portfolio")
    limits = unique(rows(data[HQ+"r40/inputs/combined.csv"]), "model")
    refs = unique(rows(data[PREV+"inputs/signs.csv"]), "interpolation", "forecast", "pair")
    grid = unique(rows(data[PREV+"inputs/common.csv"]), "security_id", "trade_side", "depth_shares")
    issues = {(s, t) for s, t, d in grid}
    maximum = {k: max(int(d) for s, t, d in grid if (s, t) == k) for k in issues}
    groups = {}
    for r in rows(data[ASTRA+"scenarios.csv"]):
        k = r["interpolation"], r["forecast"], r["portfolio"]
        groups.setdefault(k, []).append(D(r["multiplier"]))
    verify(len(groups) == 12 and all(len(v) == 60 for v in groups.values()), "scenarios")

    def table(name, *keys):
        return unique(rows((out/(name+".csv")).read_bytes()), *keys)

    orders = table("orders", "interpolation", "forecast", "ranking")
    verify(set(orders) == set(product(("separate", "once"), "HB", map("".join, permutations("HBM")))),
           "24 orders")
    witness = table("witnesses", "proof_id", "security_id", "trade_side")
    slacks = table("balances", "proof_id", "model")
    signs = table("signs", "proof_id", "higher", "lower")
    exclusions = table("exclusions", "proof_id")
    counts = Counter()
    seen = set()
    for (mode, forecast, order), row in orders.items():
        pid = row["proof_id"]
        verify(pid and pid not in seen, "proof id")
        seen.add(pid)
        counts[row["status"]] += 1
        series = {m: groups[mode, forecast, m] for m in "HBM"}
        if row["status"] == "YES":
            losses = dict.fromkeys("HBM", D(0))
            changed = 0
            for k in issues:
                w = witness[pid, *k]
                d = w["depth_shares"]
                verify(int(w["full_depth"]) == maximum[k], "full depth")
                changed += int(d) != maximum[k]
                point = grid[*k, d]
                for m in "HBM":
                    losses[m] += D(point[m+"_loss_usd"])
            verify(len(issues) == 19 and changed <= 2, "witness")
            for m, loss in losses.items():
                line, control, b = slacks[pid, m], limits[m,], books[m,]
                cap = D(control["turnover_usd"])/1000
                stock = D("0.8")*(D(b["nav_after_usd"])-loss)-D(b["equity_usd"])
                single = (D(control["loss_to_10_usd"])-loss)/10
                verify(loss == D(line["loss_usd"]) and cap == D(line["cap_usd"])
                       and cap-loss == D(line["spare_usd"]) and stock == D(line["slack80_usd"])
                       and single == D(line["slack10_usd"]) and min(loss, cap-loss, stock, single) >= 0,
                       "book "+m)
            for a, b in combinations(order, 2):
                verify_gap(signs[pid, a, b], series, books, losses[a], losses[b])
        else:
            verify(row["status"] == "NO", "unproved order")
            ex = exclusions[pid,]
            a, b = ex["higher"], ex["lower"]
            ref = refs[mode, forecast, a+"-"+b]
            cap = D(limits[a,]["turnover_usd"])/1000
            verify(order.index(a) > order.index(b) and D(ex["lower_loss_usd"]) == 0
                   and cap == D(ex["higher_loss_usd"]) == D(ref["cap_usd"]) < D(ref["lower_usd"])
                   and ex["r41_sign_cap"] == ref["sign_cap"] == "POS"
                   and ex["r41_lower_usd"] == ref["lower_usd"] and ex["r41_upper_usd"] == ref["upper_usd"],
                   "contradiction")
            verify_gap(ex, series, books, cap, D(0))
    verify(len(witness) == counts["YES"]*19 and len(slacks) == len(signs) == counts["YES"]*3
           and len(exclusions) == counts["NO"] and counts == Counter(result["orders"]), "totals")
    print("PASS", dict(counts), "depths", len(witness), "books", len(slacks), "strict signs", len(signs),
          "exclusions", len(exclusions))


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
