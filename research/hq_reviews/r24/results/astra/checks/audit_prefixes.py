"""Денежная сверка заявок трех книг на одном ряде и достижимости нуля"""
from collections import defaultdict
from fractions import Fraction as F
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from audit_cash import BASE, BOOKS, RATE, check, compare, index, inputs, keys, ledger, prices


def audit(source, result):
    books, positions, pools = inputs(source)
    bounds = index(result/"bounds.csv", BASE)
    levels = index(result/"witnesses.csv", BASE+" edge security_id side")
    fills = index(result/"witness_fills.csv", BASE+" edge security_id side model")
    crossings = index(result/"zero.csv", BASE+" security_id side")
    keys("ladders", levels, (b+(edge, sid, side) for b in bounds for edge in ("LO", "HI")
                             for date, sid, side in pools if date == b[1]))
    keys("fills", fills, (k+(m,) for k in levels for m in BOOKS))
    absent = 0
    for key, witness in levels.items():
        _, date, _, radius, mode, _, sid, side = key
        orders = pools[date, sid, side]
        row = prices(key, orders, radius, mode, witness)
        for m in BOOKS:
            qty = int(orders[m]["qty"]) if m in orders else 0
            absent += qty == 0
            prefix = row[:qty]
            gross = sum(prefix, F(0))
            walk = abs(gross-len(prefix)*F(witness["close_usd"]))
            compare(fills, key+(m,), dict(qty=qty, filled=len(prefix), gross_usd=gross,
                                          fee_usd=RATE*gross, walk_usd=walk))

    zero = []
    for key, b in bounds.items():
        lo, hi = F(b["common_lo_bp"]), F(b["common_hi_bp"])
        check(lo <= hi, key, "bounds")
        if lo <= 0 <= hi:
            zero.append(key)
            check(b["common_zero_attained"] == "YES", key, "missing zero proof")
        else:
            check(b["common_zero_attained"] == "NO", key, "zero outside")
    keys("zero", crossings, (k+(sid, side) for k in zero for date, sid, side in pools if date == k[1]))
    for key in zero:
        _, date, pair, radius, mode = key
        trades = defaultdict(dict)
        for pool, orders in pools.items():
            if pool[0] != date:
                continue
            _, sid, side = pool
            k = key+(sid, side)
            proof = crossings[k]
            w = F(proof["weight_hi"])
            check(0 <= w <= 1, k, "weight")
            first, second = [prices(k, orders, radius, mode, dict(proof, at_close=proof[name]))
                             for name in ("t_lo", "t_hi")]
            row = [(1-w)*l+w*h for l,h in zip(first, second, strict=True)]
            d = 1 if side == "BUY" else -1
            check(all(d*(b-a) >= 0 for a,b in zip(row,row[1:])), k, "sequence")
            for m, order in orders.items():
                taken = row[:int(order["qty"])]
                c = F(order["close_usd"])
                q, gross = len(taken), sum(taken, F(0))
                trades[m][sid] = side, q, gross, RATE*gross, d*(gross-q*c)
        gains = {m: ledger((date,m), books[date,m], positions, trades[m], False)["return_bp"]
                 for m in BOOKS}
        x,y = pair.split("-")
        check(gains[x] == gains[y], key, "zero violated")
    return dict(status="PASS", fills=len(fills), absent_orders=absent, zero_rows=len(crossings),
                zero_witnesses=len(zero), zero_accounts=len(zero)*len(BOOKS))


if __name__ == "__main__":
    try:
        print(json.dumps(audit(*map(Path,sys.argv[2:])), sort_keys=True))
    except (OSError, KeyError, TypeError, ArithmeticError, ValueError) as err:
        print(json.dumps(dict(status="STOP", reason=str(err)), sort_keys=True))
        sys.exit(2)
