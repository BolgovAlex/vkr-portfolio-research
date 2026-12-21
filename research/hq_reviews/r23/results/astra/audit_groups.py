"""Досверка всех полей случаев и сводок на полном покрытии R23"""
from collections import defaultdict
from fractions import Fraction as F
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from audit import GROUP, aggregate, check, compare, reference, rows, snapshots


def metrics(data):
    summary = aggregate([(f, size, l1, costs if f['status'] != "UNKNOWN" else {})
                         for f, size, l1, costs, _, _ in data])
    summary.update(
        above10_lo=sum(certain for _, _, _, _, certain, _ in data),
        above10_hi=sum(possible for _, _, _, _, _, possible in data),
        l1_full=sum(l1 == size for _, size, l1, _, _, _ in data),
        l1_partial=sum(0 < l1 < size for _, size, l1, _, _, _ in data),
        exact_gain=sum(f["status"] != "UNKNOWN" and f["visible_shares"] > l1
                       for f, _, l1, _, _, _ in data),
        n_quoted=len(data))
    for label, unknown in [("visible_", True), ("", False)]:
        sample = [costs for f, _, _, costs, _, _ in data if costs and (f['status'] == "UNKNOWN") == unknown]
        for field in ("usd", "bp", "best_usd", "best_bp", "ten_usd", "extra_usd", "extra_bp"):
            values = sorted(c[field] for c in sample)
            for p in (50, 95):
                summary[f"{label}{field}_p{p}"] = values[(p*len(values)-1)//100] if values else ""
    return summary


def run(source, output):
    book, orders = snapshots(source)
    cols = dict(summary=GROUP, symbol_summary=["symbol"]+GROUP,
                common=["symbol", "shares", "delay_ms"], liquidity=["symbol", "delay_ms", "liquidity"])
    groups = {name: defaultdict(list) for name in cols}
    raw = rows(output / "cases.csv")
    check(len(raw) == len(orders) == 2592 and {r["case_id"] for r in raw} == orders.keys(), "cases")
    for row in raw:
        cid = row["case_id"]
        o = orders[cid]
        s, side, ms = o["symbol"], o["side"], o["delay_ms"]
        size = int(o["shares"])
        sign = 1 if side == "BUY" else -1
        signal, arrival = [book[s, int(o[key])] for key in ("signal_ns", "arrival_ns")]
        check(signal["status"] == arrival["status"] == "OK", cid, "incomplete coverage")
        limit, f, top, _ = reference(signal, arrival, side, size, int(o["offset_bp"]))
        q = f["visible_shares"]
        high = q if f["status"] != "UNKNOWN" else size
        level, depth = arrival["asks" if sign == 1 else "bids"][0]
        mid = F(arrival["asks"][0][0]+arrival["bids"][0][0], 20000)
        costs = {}
        certain = possible = 0
        if q:
            usd = sign * (f["gross_usd"] - q*mid)
            best = sign * q * (F(level,10000) - mid)
            scale = F(10000,1) / (q*mid)
            costs = dict(usd=usd, bp=usd*scale, best_usd=best, best_bp=best*scale,
                         extra_usd=usd-best, extra_bp=(usd-best)*scale, ten_usd=q*mid/1000)
            upper = usd + sign*(high-q)*(F(limit,10000)-mid)
            certain = int(1000*usd > q*mid)
            possible = int(1000*upper > high*mid)
        expected = {k:v for k,v in o.items() if k != "limit_1e4"}
        expected.update(signal_row=signal["row"], arrival_row=arrival["row"], signal_age_ps=signal["age_ps"],
                        arrival_age_ps=arrival["age_ps"], status=f["status"], reason=f["reason"],
                        l1_status="FULL" if top == size else "PARTIAL" if top else "REJECT",
                        q_lo=q, q_hi=high, usd=costs.get("usd",""), bp=costs.get("bp",""),
                        certain10=certain, possible10=possible)
        check(row.keys()==expected.keys(), cid, "case columns")
        compare(cid,row,expected)
        record = f,size,top,costs,certain,possible
        key = tuple(o[k] for k in GROUP)
        groups["summary"][key].append(record)
        groups["symbol_summary"][(s,)+key].append(record)
        for symbol in ("ALL", s):
            for quantity in ("ALL", str(size)):
                groups["common"][symbol,quantity,ms].append(record)
        liquidity = "LE1" if size <= depth else ("LE5" if size <= 5*depth else "GT5")
        groups["liquidity"][s,ms,liquidity].append(record)
    counts = {}
    for table, index in cols.items():
        data = rows(output / (table+".csv"))
        keys = [tuple(row[k] for k in index) for row in data]
        check(len(data) == len(groups[table]) and set(keys)==groups[table].keys(), table, "keys")
        for key,row in zip(keys,data):
            expected = metrics(groups[table][key])
            check(row.keys()==set(expected)|set(index),table,"metric columns")
            compare(key,row,expected)
        counts[table] = len(data)
    return dict(status="PASS", groups=counts, metrics_per_group=len(expected), cases=len(raw))


if __name__ == "__main__":
    print(json.dumps(run(*map(Path,sys.argv[2:])),sort_keys=True))
