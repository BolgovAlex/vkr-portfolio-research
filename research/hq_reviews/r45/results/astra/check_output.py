"""Авторская сверка по отдельным порогам и напечатанным остаткам"""
from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source import HERE, R43, R44, checked, digest, index, rows


def verify(ok, reason):
    if not ok:
        raise ValueError(f"STOP {reason}")


def check(root, out):
    _, data = checked(root)
    result = json.loads((out/"result.json").read_bytes())
    for name, pin in result["output_sha256"].items():
        verify(digest((out/name).read_bytes()) == pin, "hash "+name)
    verify(result["transition"] == result["submission"] == "STOP" and result["price_reads"] == 0,
           "request")

    def table(name, *keys):
        return index(rows((out/(name+".csv")).read_bytes()), *keys)

    cells = table("r43_cells", "model")
    prices = index(rows(data[R43+"results/sol_4/output/prices.csv"]), "model", "security_id")
    tickets = index(rows(data[R43+"inputs/tickets.csv"]), "model", "security_id")
    count = 0
    for m in "HBM":
        row = cells[m,]
        cash, full = Q(row["cash_usd"]), Q(row["full_reserve_usd"])
        requested = {k: int(t["target"])-int(t["held"]) for k, t in tickets.items() if k[0] == m}
        verify(full == sum(n*Q(prices[k]["limit_usd"])*Q("1.0003")
                           for k, n in requested.items() if n > 0), "full")
        levels = {Q(0)}
        for k, n in requested.items():
            steps = [full*j/n for j in range(1, n+1)]
            levels.update(steps)
            count += len(steps)
            verify(int(tickets[k]["change"]) == min(n, 0)+sum(x <= cash for x in steps), "threshold count")
        lower = max(x for x in levels if x <= cash)
        upper = min(x for x in levels if x > cash)
        verify(lower == Q(int(row["lower_num"]), int(row["lower_den"])) and row["lower_included"] == "YES"
               and upper == Q(int(row["upper_num"]), int(row["upper_den"])) and row["upper_included"] == "NO",
               "cash interval")

    ledger = index(rows(data[HERE+"inputs/ledger.csv"]), "case", "model", "mode")
    fe = index(rows(data[R44+"results/sol_3/output/transfers.csv"]), "model", "mode")
    pairs = table("equivalence", "case", "model")
    keys = table("fe_keys", "model", "mode")
    verify(len(pairs) == 15 and len(keys) == 6 and len(cells) == 3, "counts")
    for case, m in product(("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY"), "HBM"):
        r = pairs[case, m]
        a, b = (ledger[case, m, mode] for mode in ("KEEP", "PLAN_CLOSE"))
        amount = Q(fe[m, "PLAN_CLOSE"]["amount_usd"])
        verify(Q(r["nav_gap_usd"]) == Q(b["nav_usd"])-Q(a["nav_usd"]) == 0
               and Q(r["cash_gap_usd"]) == Q(b["cash_close_usd"])-Q(a["cash_close_usd"]) == amount
               and Q(r["rights_gap_usd"]) == Q(b["rights_usd"])-Q(a["rights_usd"]) == -amount, "gap")
        verify(fe[m, "KEEP"]["action"] == "PRESERVE" and fe[m, "PLAN_CLOSE"]["action"] == "CLOSE"
               and keys[m, "KEEP"]["fe_open"] == keys[m, "PLAN_CLOSE"]["fe_paid"] == "YES"
               and keys[m, "KEEP"]["fe_paid"] == keys[m, "PLAN_CLOSE"]["fe_open"] == "NO"
               and r["full_state_equal"] == "NO" and r["next_orders"] == "UNKNOWN"
               and r["scope"] == "SYNTHETIC_ONLY", "state")
    for r in rows((out/"examples.csv").read_bytes()):
        for side in "ab":
            cash = Q(r["cash_"+side+"_usd"])
            verify(cash+Q(r["rights_"+side+"_usd"]) == Q(r["nav_a_usd"]) == Q(r["nav_b_usd"])
                   and int(r["buy_"+side]) == int(cash >= Q("1.0003")), "one share")
    print("PASS", len(tickets), "lines,", count, "individual steps,", len(pairs), "synthetic pairs")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
