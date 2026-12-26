"""Совместный расчет R48. Идентификаторы масок и исполненный спрос общие для всех ролей"""
from collections import Counter
from fractions import Fraction as F
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ordering import (BOOKS, HERE, HQ, INPUT, N, PAIRS, PAY, RULES, SCOPE, allocate,
                      load, micro, read, require, table, write)

ROLES = INPUT.parent/"results"


def records(role, name):
    rows = read(ROLES/role/"output"/(name+".csv"))
    require(rows and all(r["scope"] == SCOPE for r in rows), role, name)
    return rows


def keyed(rows, *keys):
    result = {tuple(r[k] for k in keys): r for r in rows}
    require(len(result) == len(rows), keys, "duplicate")
    return result


def same(row, **values):
    for k, v in values.items():
        require(F(row[k]) == v, k, row[k], v)


def sizing(data, cash, orders, prices):
    size = keyed(records("sol_1", "sizing"), "model", "payout", "rule")
    calendar = keyed(records("sol_3", "effects"), "model", "rule")
    edges = keyed(records("sol_2", "endpoints"), "model", "payout", "rule", "mask")
    require((len(size), len(calendar), len(edges)) == (12, 6, 24), "counts")
    daily = {r["book"]: r for r in read(HQ/"r21/results/sol_2/output/expected_daily.csv")
             if r["date"] == "2020-02-03"}
    payments = read(HQ/"r21/all_events.csv")
    summary = []
    for m in BOOKS:
        paid = sum(micro(r["amount_usd"]) for r in payments
                   if r["model"] == m and r["type"] == "dividend_payment")
        loss = data[m][1]
        base = daily[m]
        for rule in RULES:
            amounts = {}
            rows = orders[m]
            original = tuple(q for _, q, _ in rows)
            for p in PAY:
                left, removed = [], []
                for d in set(loss):
                    c = cash[m, p]-d
                    packet = allocate(c, rows, rule)
                    values = tuple(packet[s] for s, _, _ in rows)
                    unused = c-sum(packet[s]*u*10003 for s, _, u in rows)
                    require(unused >= 0, m, c)
                    amounts[p, d] = values
                    left.append(unused)
                    removed.append(sum(original)-sum(values))
                chosen = [amounts[p, d] for d in loss]
                same(size[m, p, rule], mask_count=N, full_count=chosen.count(original),
                     distinct_packets=len(set(chosen)), max_removed_shares=max(removed),
                     min_unused_micro=min(left), max_unused_micro=max(left))
                for mask in (0, N-1):
                    q = chosen[mask]
                    saved = sum((n-k)*prices[m, s] for k,(s,n,_) in zip(q, rows))
                    delay = 0 if p == "PLAN" else paid
                    x = edges[m,p,rule,str(mask)]
                    same(x, removed_shares=sum(original)-sum(q),
                         reserve_left_usd=F(cash[m,p]-loss[mask]-sum(k*u*10003 for k,(_,_,u) in zip(q, rows)), 10**6),
                         cash_usd=F(base["archive_settled_usd"])+F(saved*10003-loss[mask]-delay, 10**6),
                         sales_due_usd=F(base["archive_unsettled_usd"]),
                         rights_usd=F(base["archive_rights_usd"])+F(delay, 10**6),
                         equity_usd=F(base["archive_equity_usd"])-F(saved,100),
                         nav_usd=F(base["archive_nav_usd"])+F(saved*3-loss[mask], 10**6))
            def impact(d):
                change = [a-b for a,b in zip(amounts[PAY[0],d], amounts[PAY[1],d])]
                return sum(abs(k) for k in change), sum(k*u*10000 for k,(_,_,u) in zip(change,rows))
            impacts = {d: impact(d) for d in set(loss)}
            l1, usd = zip(*(impacts[d] for d in loss))
            changes = N-l1.count(0)
            same(calendar[m,rule], changed_masks=changes, max_l1_shares=max(l1),
                 min_delta_limit_nominal_micro=min(usd), max_delta_limit_nominal_micro=max(usd),
                 negative_nominal_masks=sum(v < 0 for v in usd))
            summary.append(dict(model=m, rule=rule, masks=N, changed_by_payout=changes,
                                full_plan=size[m,PAY[0],rule]["full_count"],
                                full_delay=size[m,PAY[1],rule]["full_count"],
                                nominal_min_micro=min(usd), nominal_max_micro=max(usd), scope=SCOPE))
    print("MATCH 12 sizing profiles, 24 endpoints, 6 payout comparisons")
    return summary


def difference(nav, data):
    pairs = keyed([r for r in records("sol_2","pairs") if r["metric"] == "nav"], "pair", "payout", "rule")
    bounds = keyed(records("astra","ranges"), "pair", "payout")
    pay = keyed(records("sol_3","nav_signs"), "pair", "rule")
    require((len(pairs), len(bounds), len(pay)) == (12,6,6), "pairs")
    for a,b in PAIRS:
        name = a+"-"+b
        gaps = {}
        for j,(p,rule) in enumerate((p,r) for p in PAY for r in RULES):
            def values(book):
                _, loss, refunds = data[book]
                return (nav[book]-d+refunds[d][j] for d in loss)
            g = [x-y for x,y in zip(values(a),values(b))]
            gaps[p,rule] = g
            same(pairs[name,p,rule], at_mask_0=F(g[0],10**6), minimum=F(min(g),10**6),
                 maximum=F(max(g),10**6), strict_flips=sum(v*g[0] < 0 for v in g), ties=g.count(0))
            if rule == "FLOOR":
                same(bounds[name,p], corner_min_usd=F(min(g),10**6), corner_max_usd=F(max(g),10**6),
                     corner_negative=sum(v<0 for v in g), corner_positive=sum(v>0 for v in g),
                     corner_zero=g.count(0))
        for rule in RULES:
            same(pay[name,rule], delay_only_strict_reversal_masks=sum(x*y < 0 for x,y in
                 zip(gaps[PAY[0],rule],gaps[PAY[1],rule])))
    print("MATCH 12 NAV comparisons, 6 corner ranges and 6 payment-only counts")
    return bounds


def vectors(nav, data, cash, orders, prices, bounds):
    z = {r["vector_id"]: tuple(F(r["z"+str(i)]) for i in range(14)) for r in records("astra","vectors")}
    thresholds = keyed(records("astra","thresholds"), "pair", "payout", "goal")
    cases = records("astra","witnesses")
    require(len(thresholds)==12 and len(cases)==54, "witness count")
    for row in cases:
        tag, p, label = row["case"], row["payout"], row["pair"]
        limit = F(row["t"])
        if not tag.startswith("INDEPENDENT"):
            require(row["left_vector"] == row["right_vector"], label)
        values = []
        for m,side in zip(label.split("-"), ("left","right")):
            vector = z[row[side+"_vector"]]
            require(0 <= min(vector) <= max(vector) <= limit <= 1, tag)
            extra = sum(data[m][1][1<<i]*v for i,v in enumerate(vector))
            q = allocate(cash[m,p]-extra, orders[m], "FLOOR")
            refund = sum(3*prices[m,s]*(n-q[s]) for s,n,_ in orders[m])
            value = (nav[m]-extra+refund)/10**6
            require(value == F(row[side+"_at_usd"]) == F(row[side+"_nav_usd"]), label, tag)
            values.append(value)
        gap = values[0]-values[1]
        same(row, difference_usd=gap)
        if tag in ("EQUAL","REVERSE"):
            edge = thresholds[label,p,tag]
            if row["stage"] == "INTERIOR":
                require(gap*F(edge["initial_usd"]) < 0 and
                        0 <= limit-F(edge["inf_t"]) <= F(1,10**8), label, tag)
            else:
                require(gap == 0 and limit == F(edge["inf_t"]), label, tag)
        else:
            field = tag.lower().replace("shared_", "")+"_usd"
            require(gap == F(bounds[label,p][field]), label, tag)
    print("MATCH 54 exact vector valuations including equality and reversal thresholds")


def shocks_check(shocks, cash, orders, data):
    remaining = {(m,p): cash[m,p]-sum(q*u*10003 for _,q,u in orders[m]) for m in BOOKS for p in PAY}
    limits = records("sol_4","frontiers")
    require(len(limits)==125, "frontiers")
    for row in limits:
        p = row["payout"]
        mask, k = int(row["mask"]), int(row["k_cents"])
        require(mask.bit_count() == int(row["changed_count"]), mask)
        left = {}
        for m in BOOKS:
            loss = sum(min(k,int(r["limit_cents"])-int(r["archive_cents"])) * int(r[m+"_qty"])*10003
                       for i,r in enumerate(shocks) if mask & (1<<i))
            left[m] = remaining[m,p]-loss
            require(left[m] == int(row[m.lower()+"_balance_micro"]), m, k)
        key = row["condition"]
        rank = {"AT_LEAST_1":0, "AT_LEAST_2":1, "ALL_3":2}
        margin = -left[key] if key in left else -sorted(left.values())[rank[key]]
        require(int(row["previous_best_margin_micro"]) <= 0 < margin == int(row["margin_micro"]), row)
    sums = Counter()
    for r in records("sol_4","shapley"):
        for metric in ("indicator_shapley","shortfall_shapley_usd"):
            if r[metric]:
                sums[r["payout"], r["condition"], metric] += F(r[metric])
    for p in PAY:
        deficits = {m: data[m][1][-1]-remaining[m,p] for m in BOOKS}
        require(min(deficits.values()) > 0, p)
        for key in (*BOOKS, "ALL_FAIL"):
            require(sums[p,key,"indicator_shapley"]==1, p,key)
        for key in (*BOOKS, "MAX_SHORTFALL"):
            cost = deficits[key] if key in deficits else max(deficits.values())
            require(sums[p,key,"shortfall_shapley_usd"]*10**6==cost, p,key)
    print("MATCH 125 threshold witnesses and 16 Shapley totals")


def run(dest):
    nav, cash, shocks, buys, prices = load()
    orders = {m: [(r["security_id"],int(r["quantity"]),int(r["limit_cents"]))
                  for r in buys if r["model"] == m] for m in BOOKS}
    data = {m: table(m,cash,shocks,buys,prices) for m in BOOKS}
    cut = sizing(data,cash,orders,prices)
    bounds = difference(nav,data)
    vectors(nav,data,cash,orders,prices,bounds)
    shocks_check(shocks,cash,orders,data)
    dest.mkdir()
    write(dest/"availability.csv", cut)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
