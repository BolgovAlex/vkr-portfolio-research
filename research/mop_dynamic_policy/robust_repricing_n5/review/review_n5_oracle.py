#!/usr/bin/env python3
"""Independent R18 N5 check on pinned packets. No trading or data outside the fixed slices."""
import csv
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction as Q
import hashlib
from itertools import product
import json
from math import lcm
from pathlib import Path
import sys

FEE = Q(3, 10000)
TOTAL = Q(4, 5)
NAME = Q(1, 10)
ZERO = Q(0)
PINS = {
    "research/hq_reviews/r17/packets.csv": "ba85a2dfc7ef3d049f5d2ec78718fc641b7916cc62c3c3f61d939eacf08bb635",
    "research/hq_reviews/r17/limits.csv": "37e335183f02e5e46b352c666a85312f580550f9cf02a331046a2f797a980a65",
    "research/mop_dynamic_policy/robust_buy_reduction_n4/results/frontiers.csv": "de44b6d02b08ab5ca074cbaf8a760feedc5db9a2cf91724d676a26509b9fca70",
    "research/hq_reviews/r18/joint.csv": "1c79187f097872ccb98ff3ba934d081ac07352d99986a09eaebdb0916a3c5695",
}


def pinned_rows(root, rel):
    data = (root / rel).read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[rel]:
        raise ValueError(f"Unmatched input bytes: {rel}")
    return list(csv.DictReader(data.decode().splitlines()))


def index(rows, columns):
    keyed = {tuple(r[k] for k in columns): r for r in rows}
    assert len(keyed) == len(rows)
    return keyed


def CUSIPs(rows):
    return tuple(r[0] for r in rows)


def parse(root):
    packets, limits, n4, joint = (pinned_rows(root, rel) for rel in PINS)
    base_key = ("model", "signal", "rule")
    states = index([r for r in limits if r["scenario"] == "start"], base_key)
    panels = defaultdict(list)
    for r in packets:
        panels[tuple(r[k] for k in base_key)].append((r["security_id"], int(r["held"]), Q(r["mark"]),
                                                   int(r["sent"]), Q(r["limit"]) if r["limit"] else None))
    n4 = index([r for r in n4 if r["criterion"] == "strict"], (*base_key, "prices"))
    joint = index(joint, (*base_key, "prices"))
    assert len(states) == len(panels) == 48 and len(n4) == len(joint) == 96
    assert panels.keys() == states.keys()
    for k, rows in panels.items():
        rows.sort()
        assert len(set(CUSIPs(rows))) == len(rows)
        assert all(n >= 0 and n + s >= 0 and p > 0 and (s == 0) == (a is None)
                   and (a is None or a > 0) for _, n, p, s, a in rows)
        assert all(a >= p for _, _, p, s, a in rows if s > 0)
        assert all(a <= p for _, _, p, s, a in rows if s < 0)
        state = states[k]
        reserves = sum(s * a * (1 + FEE) for _, _, _, s, a in rows if s > 0)
        assert reserves == Q(state["sent_reserve_usd"]) <= Q(state["cash_usd"])
        nominal = sum(n * p for _, n, p, _, _ in rows)
        assert Q(state["risky_slack_usd"]) == TOTAL * Q(state["nav_usd"]) - nominal
        assert Q(state["name_slack_usd"]) == NAME * Q(state["nav_usd"]) - max(n * p for _, n, p, _, _ in rows)
    return panels, states, n4, joint


def values(nav, cash, rows, deals, executions, new_prices):
    """Direct account at a specified valuation corner and hypothetical execution."""
    assert all(n + s >= 0 for (_, n, _, _, _), s in zip(rows, executions))
    nonstock_open = nav - sum(n * p for _, n, p, _, _ in rows)
    bank_and_receivables = nonstock_open - sum(a * (s + FEE * abs(s)) for a, s in zip(deals, executions))
    assessed_positions = tuple(p * (n + s) for p, (_, n, _, _, _), s in zip(new_prices, rows, executions))
    final_nav = bank_and_receivables + sum(assessed_positions)
    settled_after_limit_reserve = cash - sum((1 + FEE) * a * s
        for (_, _, _, _, a), s in zip(rows, executions) if s > 0)
    return {"CASH": settled_after_limit_reserve, "NAV": final_nav, "ALL": TOTAL * final_nav - sum(assessed_positions),
            **{r[0]: NAME * final_nav - v for r, v in zip(rows, assessed_positions)}}


def formulate(nav, cash, rows, deals, rho):
    k = len(rows)
    metrics = ("CASH", "NAV", "ALL", *CUSIPs(rows))
    zeros = (0,) * k
    compiled = []
    for metric in metrics:
        if metric == "CASH":
            corner = (0,) * k
        elif metric == "ALL":
            corner = (1,) * k
        else:
            corner = tuple(1 if r[0] == metric else -1 for r in rows)
        stress = tuple(p * (1 + a * rho) for (_, _, p, _, _), a in zip(rows, corner))
        offset = values(nav, cash, rows, deals, zeros, stress)[metric]
        effects = []
        for i, (_, _, _, sent, _) in enumerate(rows):
            if sent == 0:
                effects.append(ZERO)
                continue
            one = list(zeros)
            one[i] = 1 if sent > 0 else -1
            effects.append(values(nav, cash, rows, deals, one, stress)[metric] - offset)
        compiled.append((metric, offset, tuple(effects), corner))
    denom = lcm(*(v.denominator for _, b, diffs, _ in compiled for v in (b, *diffs)))
    return denom, [(k, int(b * denom), tuple(int(v * denom) for v in ds), a) for k,b,ds,a in compiled]


def buys(rows, alpha):
    return tuple((alpha*q).__floor__() if q > 0 else 0 for _, _, _, q, _ in rows)


def chosen(rows, buy_sizes, diffs, hypothesis):
    result = []
    for (_, _, _, sent, _), n, diff in zip(rows, buy_sizes, diffs):
        if sent > 0:
            result.append(n if diff < 0 else 0)
        else:
            result.append(sent if (hypothesis == "II" and sent < 0) or diff < 0 else 0)
    return tuple(result)


def stocks(rows, sizes):
    return sum(p*n for (_, _, p, _, _), n in zip(rows, sizes))


def reserve(rows, sizes):
    return sum(a*n*(1+FEE) for (_, _, _, q, a), n in zip(rows, sizes) if q > 0)


def extrema(rows, buy_sizes, bank, hypothesis):
    denom, form = bank
    answer = {}
    for key, base, diffs, corner in form:
        position = chosen(rows, buy_sizes, diffs, hypothesis)
        result = base + sum(abs(q)*c for q,c in zip(position,diffs) if q)
        answer[key] = (Q(result, denom), position, corner)
    return answer


def feasible(evaluation):
    return all(v[0] >= 0 and (k != "NAV" or v[0] > 0) for k, v in evaluation.items())


def evidence(nav, cash, rows, deals, rho, extrema_table, metric):
    slack, mask, corner = extrema_table[metric]
    amounts = tuple(p * (1 + s*rho) for (_, _, p, _, _), s in zip(rows, corner))
    direct = values(nav, cash, rows, deals, mask, amounts)
    assert direct[metric] == slack
    return {"constraint": metric, "slack": slack, "signed_fills": {r[0]: x for r,x in zip(rows,mask) if x},
            "valuation_prices": {r[0]: p for r,p in zip(rows, amounts)}, "nav": direct["NAV"]}


def optimize(nav, cash, rows, points, deals, rho, hypothesis, bank=None):
    if bank is None:
        bank = formulate(nav, cash, rows, deals, rho)
    def ev(i):
        return extrema(rows, buys(rows, points[i]), bank, hypothesis)

    begin, end = ev(0), ev(len(points)-1)
    if not feasible(begin):
        lo, hi = None, 0
    elif feasible(end):
        lo, hi = len(points)-1, None
    else:
        lo, hi = 0, len(points)-1
        while hi-lo > 1:
            mid = (hi+lo)//2
            if feasible(ev(mid)):
                lo = mid
            else:
                hi = mid
    bad = None
    if hi is not None:
        fail = ev(hi)
        failed = sorted(k for k, (v,_,_) in fail.items() if v < 0 or (k == "NAV" and v == 0))
        assert failed
        k = min(failed, key=lambda k: (fail[k][0], k))
        bad = evidence(nav, cash, rows, deals, rho, fail, k)
    if lo is None:
        return {"status": "STOP", "feasible_through": None, "supremum": None,
                "first_bad": points[hi], "last_left": None, "last_buys": None, "bad": bad}
    final = ev(lo)
    assert feasible(final)
    amount = buys(rows, points[lo])
    base = tuple(max(0, r[3]) for r in rows)
    delta = tuple(a-b for a,b in zip(base,amount))
    if hi is None:
        assert amount == base
        status = "FULL"
    elif sum(amount) == 0:
        assert sum(base) > 0
        status = "ZERO_ONLY"
    else:
        status = "REDUCED"
    left = max((Q(n, r[3]) for n,r in zip(amount,rows) if r[3]>0), default=ZERO)
    assert buys(rows, left) == amount
    if hi is not None:
        assert left < points[hi] and buys(rows, (left+points[hi])/2) == amount
    mandatory = {"CASH", "NAV", "ALL"}
    name = min(CUSIPs(rows), key=lambda k: (final[k][0], k))
    return {"status": status, "feasible_through": hi is None, "supremum": points[hi] if hi is not None else Q(1),
            "first_bad": points[hi] if hi is not None else None, "last_left": left,
            "last_buys": {r[0]: n for n,r in zip(amount,rows) if n}, "shares_removed": sum(delta),
            "rows_trimmed": sum(n>0 for n in delta), "rows_removed": sum(n>0 and not m for n,m in zip(delta,amount)),
            "nominal_removed": stocks(rows, delta), "reservation_locked": reserve(rows, amount),
            "reservation_released": reserve(rows, delta),
            "slacks": {k: final[k][0] for k in sorted(mandatory | {name})}, "tightest_name": name, "bad": bad}


def points_for(rows):
    return sorted({Q(k, s) for _, _, _, s, _ in rows if s > 0 for k in range(s+1)} | {Q(0), Q(1)})


def controls():
    equal = (("ONE", 0, Q(9), 1, Q(9)),)
    exact_nav = Q("90.0027")
    remain = optimize(exact_nav, exact_nav, equal, points_for(equal), (Q(9),), Q(0), "I")
    hit = optimize(exact_nav, exact_nav, equal, points_for(equal), (Q(9),), Q("0.0001"), "II")
    assert remain["status"] == "FULL" and remain["slacks"]["ONE"] == 0
    assert hit["status"] == "ZERO_ONLY" and hit["first_bad"] == 1 and hit["bad"]["slack"] == Q("-0.00081")
    rows = (("A", 3, Q(7), -2, Q("6.65")), ("B", 2, Q(11), 0, None), ("C", 0, Q(9), 4, Q("9.45")))
    for mode, bp, hypothesis in product(("mark", "limit"), (0, 1, 10, 100), ("I", "II")):
        rho = Q(bp, 10000)
        deals = tuple(r[2] if mode=="mark" or not r[3] else r[4] for r in rows)
        bank = formulate(Q(250), Q(35), rows, deals, rho)
        sizes = (0, 0, 3)
        table = extrema(rows, sizes, bank, hypothesis)
        exact = defaultdict(list)
        intervals = (range(-2,1) if hypothesis=="I" else [-2], [0], range(4))
        for signed, directions in product(product(*intervals), product((-1,1), repeat=len(rows))):
            prices = tuple(r[2]*(1+a*rho) for r,a in zip(rows,directions))
            for k,v in values(Q(250), Q(35), rows, deals, signed, prices).items():
                exact[k].append(v)
        assert {k:min(v) for k,v in exact.items()} == {k:v[0] for k,v in table.items()}
    at_open = (("A", 0, Q(5), 3, Q(5)),)
    test = optimize(Q("100.003"), Q(100), at_open, points_for(at_open), (Q(5),), Q(0), "I")
    assert test["status"] == "REDUCED" and test["last_left"] == Q(2,3) and test["supremum"] == 1 and not test["feasible_through"]
    return {"single_name_drifts_past_equal_lot": "PASS", "open_supremum": "PASS", "brute_quantity_price_corners": "PASS"}


def reference_check(panels, states, n4, joint, points):
    n4base = {}
    counts = Counter()
    for key in sorted(n4):
        model, signal, rule, mode = key
        k = (model, signal, rule)
        copied = n4[key]
        rows = panels[k]
        nav, cash = Q(states[k]["nav_usd"]), Q(states[k]["cash_usd"])
        deals = tuple(r[2] if mode=="mark" or not r[3] else r[4] for r in rows)
        base = optimize(nav, cash, rows, points[k], deals, ZERO, "I")
        n4base[key] = base
        ref = joint[key]
        assert ref["n4_status"] == copied["status"] and ref["alpha"] == copied["last_package_left"]
        if base["status"] == "STOP":
            assert copied["status"].startswith("STOP") and ref["status"] == "N4_STOP" and not ref["radius"]
            counts["n4_stop"] += 1
            continue
        assert copied["status"] == base["status"] and base["last_left"] == Q(copied["last_package_left"])
        assert base["supremum"] == Q(copied["alpha_supremum"]) and base["feasible_through"] == bool(int(copied["alpha_supremum_attained"]))
        assert base["shares_removed"] == int(copied["buy_shares_removed"])
        assert base["nominal_removed"] == Q(copied["nominal_removed_usd"])
        assert base["reservation_released"] == Q(copied["released_limit_reserve_usd"])
        rho = Q(ref["radius"])
        sizes = buys(rows, base["last_left"])
        observed = extrema(rows, sizes, formulate(nav,cash,rows,deals,rho), "I")
        assert feasible(observed)
        name = ref["tightest"]
        if rho < 1:
            assert observed[name][0] == 0
            filled_ids = set(ref["filled_ids"].split("|"))
            cap_mask = tuple(r[3] if r[3] < 0 and r[0] in filled_ids else n if r[3] > 0 and r[0] in filled_ids else 0
                             for r,n in zip(rows,sizes))
            signs = tuple(1 if name in ("ALL", r[0]) else -1 for r in rows)
            stressed = lambda x: tuple(r[2]*(1+s*x) for r,s in zip(rows,signs))
            assert values(nav,cash,rows,deals,cap_mask,stressed(rho))[name] == 0
            assert values(nav,cash,rows,deals,cap_mask,stressed((rho+1)/2))[name] < 0
        for bp in (1,10,100):
            counts[f"joint_safe_{bp}bp"] += rho >= Q(bp,10000)
        counts["n4_allowed"] += 1
    assert counts == {"n4_stop": 63, "n4_allowed": 33, "joint_safe_1bp": 28, "joint_safe_10bp": 18, "joint_safe_100bp": 7}
    return n4base, dict(counts)


def run(root):
    panels, states, n4, joint = parse(root)
    points = {k: points_for(r) for k,r in panels.items()}
    base, refs = reference_check(panels,states,n4,joint,points)
    proof = controls()
    results = {}
    counters = defaultdict(Counter)
    paired = defaultdict(Counter)
    changes = {}
    no_sales = 0
    for (model, signal, rule), rows in sorted(panels.items()):
        nav = Q(states[model,signal,rule]["nav_usd"])
        cash = Q(states[model,signal,rule]["cash_usd"])
        for mode, bp in product(("mark", "limit"), (0,1,10,100)):
            rho = Q(bp, 10000)
            prices = tuple(r[2] if mode=="mark" or not r[3] else r[4] for r in rows)
            bank = formulate(nav,cash,rows,prices,rho)
            key = (model, signal, rule, mode, str(bp))
            responses = {}
            for h in ("I","II"):
                result = base[model, signal, rule, mode] if bp==0 and h=="I" else optimize(
                    nav,cash,rows,points[model,signal,rule],prices,rho,h,bank)
                results["/".join((*key,h))] = result
                responses[h] = result
                counters[f"{rule}/{mode}/{bp}/{h}"][result["status"]] += 1
            def size(r):
                return r["status"] != "STOP", r["supremum"] or ZERO, r["feasible_through"] or False
            left, right = map(size, responses.values())
            assert left <= right
            paired[f"{rule}/{mode}/{bp}"]["recovered" if not left[0] and right[0] else
                                             "extended" if right>left else "same"] += 1
            if not any(r[3]<0 for r in rows):
                no_sales += 1
                assert responses["I"] == responses["II"]
            if (model,signal,rule,mode)==("B","2020-02-28","archive","mark") and bp in (1,10):
                selected = buys(rows, Q(joint[model,signal,rule,mode]["alpha"]))
                denom, form = bank
                issue = "CUSIP.760759100"
                rival = CUSIPs(rows).index("CUSIP.233331107")
                coef = next(c[rival] for k, _, c, _ in form if k==issue)
                witness = evidence(nav,cash,rows,prices,rho,extrema(rows,selected,bank,"I"),issue)
                changes[bp] = {"marginal_sale": Q(coef,denom), "sale_in_witness": witness["signed_fills"].get(rows[rival][0],0),
                               "alpha": Q(joint[model,signal,rule,mode]["alpha"]), "constraint": issue, "sale_id": rows[rival][0]}
    assert len(results) == 768 and changes[1]["marginal_sale"] < 0 < changes[10]["marginal_sale"]
    assert changes[1]["sale_in_witness"] == -29 and changes[10]["sale_in_witness"] == 0
    return {"schema": "n5_independent_oracle", "inputs":PINS,"controls":proof,"references":refs,
            "price_case_counts":dict(counters), "pair_counts":dict(paired), "no_sales_pairs": no_sales,
            "mask_switch_B_2020_02_28":changes,"rows":results,"engine_calls":0,"optimizer_calls":0}


def encode(report):
    return (json.dumps(report,indent=2,sort_keys=True,ensure_ascii=False,default=str)+"\n").encode()


if __name__ == "__main__":
    sys.stdout.buffer.write(encode(run(Path(sys.argv[1]))))
