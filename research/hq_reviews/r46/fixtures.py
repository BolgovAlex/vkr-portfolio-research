"""Искусственные котировки по протоколу R46, без подключения рыночных источников"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import SCOPE, SID, check, index, output, read, save

CASES = ("DENSE", "WALK", "LAG", "THIN", "EDGE", "BUY_ONLY", "SELL_ONLY")


def levels(case, mark, limit, side, size):
    base = [max(1, size//5), max(1, size//3), size, size]
    if case == "DENSE":
        base = [size]*4
    if case == "THIN":
        base[:3] = [max(1, size//10)]*3
    if case == "EDGE":
        mid = limit-5*side
        widths = [1, 3, 5, 6]
    elif (case == "BUY_ONLY" and side < 0) or (case == "SELL_ONLY" and side > 0):
        mid = limit
        widths = [1, 3, 8, 9]
    else:
        mid = mark+side*4*(case == "LAG")
        widths = [1, 3, 8, abs(mid-limit)+1]
    check(widths == sorted(set(widths)) and mid > widths[-1], case, mark)
    return [(mid-w, mid+w, q) for w, q in zip(widths, base)]


def build(dest):
    terms = index(read("r44/inputs/conditions.csv"), SID)
    packets = [r for r in output("sol_1", "packets") if int(r["change"])]
    check(set(terms) == {(r[SID],) for r in packets} and len(packets) == 41, "universe")
    depth, slices = [], []
    for case in CASES:
        for (sid,), t in sorted(terms.items()):
            orders = [r for r in packets if r[SID] == sid]
            side = 1 if t["trade_side"] == "BUY" else -1
            mark, limit = int(t["mark_cents"]), int(t["limit_cents"])
            check(all(side*int(r["change"]) > 0 and int(r["limit_cents"]) == limit
                      for r in orders), sid)
            size = max(abs(int(r["change"])) for r in orders)
            book = levels(case, mark, limit, side, size)
            for i, (bid, ask, qty) in enumerate(book, 1):
                depth.append(dict(case=case, security_id=sid, arrival_ms=100*(case == "LAG"),
                                  level=i, bid_cents=bid, bid_qty=qty, ask_cents=ask,
                                  ask_qty=qty, scope=SCOPE))
            for r in orders:
                remaining = side*int(r["change"])
                for i, (bid, ask, qty) in enumerate(book, 1):
                    price = ask if side == 1 else bid
                    taken = min(remaining, qty) if side*(price-limit) <= 0 else 0
                    slices.append(dict(case=case, model=r["model"], security_id=sid,
                                       level=i, price_cents=price, signed_qty=taken*side, scope=SCOPE))
                    remaining -= taken
                check(taken == 0 and remaining >= 0, case, sid)
    check(len(depth) == 532 and len(slices) == 1148, "coverage")
    save(dest/"depth.csv", depth)
    save(dest/"slices.csv", slices)
    print("SYNTHETIC_ONLY 7 scenarios x 19 issues x 4 levels, 287 order tests")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
