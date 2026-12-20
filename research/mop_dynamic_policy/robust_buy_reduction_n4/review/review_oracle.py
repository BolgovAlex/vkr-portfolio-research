"""Independent exact replay of R17 alpha jumps on the published packet snapshots."""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
from math import ceil, floor
from pathlib import Path
import csv
import io
import json
import sys

HQ = "research/hq_reviews/r17/"
N2 = "research/mop_dynamic_policy/lot_boundary_n2/package/decisions.csv"
PINS = {
    HQ + "packets.csv": "ba85a2dfc7ef3d049f5d2ec78718fc641b7916cc62c3c3f61d939eacf08bb635",
    HQ + "limits.csv": "37e335183f02e5e46b352c666a85312f580550f9cf02a331046a2f797a980a65",
    N2: "3ffaeb6be755832d49601a2451b7657412d9cc12dd6ecd34219a6b2739292c17",
}
FEE = F("0.0003")
BAND = F("0.05")
TOTAL, NAME = F("0.8"), F("0.1")
UNIT = 10**9


def check(ok, why):
    if not ok:
        raise ValueError(why)


def read_inputs(root):
    data = {}
    for path, digest in PINS.items():
        raw = (root / path).read_bytes()
        check(sha256(raw).hexdigest() == digest, f"input sha256 mismatch: {path}")
        data[path] = raw
    return {path: list(csv.DictReader(io.StringIO(raw.decode()))) for path, raw in data.items()}


def key(row):
    return row["model"], row["signal"], row["rule"]


def num(s):
    f = F(s)
    check(f.denominator == 1, "integral quantity required")
    return f.numerator


def as_units(values):
    units = [F(x) * UNIT for x in values]
    check(all(x.denominator == 1 for x in units), "fixed exact cash units do not represent the input")
    return tuple(x.numerator for x in units)


def as_money(units):
    return format(Decimal(units) / Decimal(UNIT), "f")


def quote(mark, signed):
    if signed > 0:
        return F(floor(100 * mark * (1 + BAND)), 100)
    if signed < 0:
        return F(ceil(100 * mark * (1 - BAND)), 100)
    return mark


def reserve(marks, signed):
    return (1 + FEE) * sum(d * quote(p, d) for p, d in zip(marks, signed, strict=True) if d > 0)


def post_fill(nav, cash, held, marks, prices, signed):
    value = sum((h + d) * p for h, d, p in zip(held, signed, marks, strict=True))
    gross_buy = sum(d * a for d, a in zip(signed, prices, strict=True) if d > 0)
    fee = FEE * sum(abs(d) * a for d, a in zip(signed, prices, strict=True))
    slippage = sum(d * (a - p) for d, a, p in zip(signed, prices, marks, strict=True))
    post_nav = nav - fee - slippage
    stock = [(h + d) * p for h, d, p in zip(held, signed, marks, strict=True)]
    return (
        [cash - gross_buy * (1 + FEE), post_nav, TOTAL * post_nav - value]
        + [NAME * post_nav - x for x in stock]
        + [h + d for h, d in zip(held, signed, strict=True)]
    )


def local_movements(nav, cash, held, marks, prices, sides):
    zero = [0] * len(held)
    baseline = post_fill(nav, cash, held, marks, prices, zero)
    moves = []
    for i, side in enumerate(sides):
        one = zero.copy()
        one[i] = side
        observation = post_fill(nav, cash, held, marks, prices, one)
        moves.append([x - start for x, start in zip(observation, baseline, strict=True)])
    return baseline, [tuple(col) for col in zip(*moves, strict=True)]


def check_hq(box, hq, ids, initial):
    n = len(ids)
    risk = box[2]
    names = box[3:3+n]
    reported = (F(hq["risky_slack_usd"]), F(hq["name_slack_usd"]), hq["tightest"],
                num(hq["violating_names"]), num(hq["new_name_violations"]), num(hq["new_total_violation"]))
    expected = (risk, min(names), ids[names.index(min(names))],
                sum(x < 0 for x in names),
                sum(x < 0 <= y for x, y in zip(names, initial[3:3+n], strict=True)),
                int(risk < 0 <= initial[2]))
    check(reported == expected, f'{key(hq)} {hq["scenario"]}: inconsistent R17 slack')


def control():
    params = (F("100.003"), F("100.003"), [0], [F(5)], [F(5)], [1])
    start, move = local_movements(*params)
    def minimum(base, columns, cap):
        return [s + sum(min(a, 0) * q for a, q in zip(col, cap, strict=True))
                for s, col in zip(base, columns, strict=True)]
    check(minimum(start, move, [2])[3] == 0 and minimum(start, move, [3])[3] < 0, "boundary equality")
    N, C, h, p = F(100), F(89), [1, 1], [F(10), F(1)]
    start, move = local_movements(N, C, h, p, p, [1, -1])
    check(minimum(start, move, [0, 1])[3] == F("-0.00003"), "sales commission only")
    N, C, h, p, sides = F(80), F(24), [3, 0, 4], [F("9.25"), F("2.50"), F("6.35")], [-1, 1, -1]
    a = [quote(mark, side) for mark, side in zip(p, sides, strict=True)]
    start, move = local_movements(N, C, h, p, a, sides)
    cap = [3, 6, 2]
    fills = [[s * q for s, q in zip(sides, t, strict=True)] for t in product(*(range(q + 1) for q in cap))]
    expected = list(map(min, zip(*(post_fill(N, C, h, p, a, d) for d in fills), strict=True)))
    check(minimum(start, move, cap) == expected, "full integer box enumeration")
    check(sorted({F(0), F(1)} | {F(k, 2) for k in (1, 2)} | {F(k, 4) for k in (1, 2, 3, 4)})
          == [F(0), F(1, 4), F(1, 2), F(3, 4), F(1)], "coincident jumps")


def replay_case(label, nav, cash, ids, held, mark, limit, sent, initial, hq):
    n = len(ids)
    side = [-1 if d < 0 else 1 for d in sent]
    keys = ["cash", "nav", "total"] + [f"name:{k}" for k in ids] + [f"holding:{k}" for k in ids]
    strong = [0, 1] + [0] * (1 + 2*n)
    weak = [0, 1] + [min(0, x) for x in as_units(initial)[2:3+n]] + [0] * n
    spans = sorted({F(0), F(1)} | {F(k, q) for q in sent if q > 0 for k in range(1, q + 1)})
    result = {}
    previous = None

    for mode, prices in (("mark", mark), ("limit", limit)):
        base, move = local_movements(nav, cash, held, mark, prices, side)
        origins, cols = as_units(base), tuple(as_units(col) for col in move)
        coefficients = [tuple(min(0, a) for a in col) for col in cols]
        active = [[(i, a) for i, a in enumerate(row) if a] for row in coefficients]
        last, first = {"strict": None, "weak": None}, {"strict": None, "weak": None}
        previous = None
        for alpha in spans:
            cap = tuple(-d if d < 0 else alpha.numerator * d // alpha.denominator for d in sent)
            slacks = tuple(s + sum(a * cap[i] for i, a in drop) for s, drop in zip(origins, active, strict=True))
            if previous is not None:
                check(all(x <= y for x, y in zip(slacks, previous, strict=True)), f"{label} non-monotone slacks at {alpha}")
            previous = slacks
            if alpha == 1:
                check_hq([F(s, UNIT) for s in slacks], hq["box_" + mode], ids, initial)
                check_hq(post_fill(nav, cash, held, mark, prices, sent), hq["full_" + mode], ids, initial)
            for tag, thresholds in (("strict", strong), ("weak", weak)):
                worst = [i for i, (s,t) in enumerate(zip(slacks, thresholds, strict=True)) if s < t]
                if not worst:
                    check(first[tag] is None, f"{label} returned to admissibility at {alpha}")
                    last[tag] = (alpha, cap, slacks)
                elif first[tag] is None:
                    j = min(worst, key=lambda i: (slacks[i] - thresholds[i], keys[i]))
                    if alpha == 0 and any(s < t for s, t in zip(origins, thresholds, strict=True)):
                        j = min((i for i, (s,t) in enumerate(zip(origins,thresholds,strict=True)) if s < t),
                                key=lambda i: (origins[i]-thresholds[i], keys[i]))
                    first[tag] = (alpha, cap, slacks, j)

        for tag, thresholds in (("strict", strong), ("weak", weak)):
            good, bad = last[tag], first[tag]
            args = {"points": len(spans)}
            if bad is None:
                kind = "full"
            elif good is not None:
                kind = "trim"
            elif any(s < t for s, t in zip(origins, thresholds, strict=True)):
                kind = "initial"
            else:
                kind = "sales_only"
            args["status"] = kind
            if good is not None:
                idx, cap, slacks = good
                lo = max((F(q, d) for d, q in zip(sent, cap, strict=True) if d > 0), default=F(0))
                check(idx == lo, f"{label} last package left endpoint")
                reductions = [max(d-q, 0) for d, q in zip(sent, cap, strict=True)]
                args.update(last_left=str(lo), alpha_domain="[0,1]" if bad is None else "[0," + str(bad[0]) + ")",
                            reduced_rows=sum(r > 0 for r in reductions),
                            cancelled_buys=sum(d > 0 and q == 0 for d, q in zip(sent, cap, strict=True)),
                            shares=sum(reductions), lost_notional=str(sum(d * p for d,p in zip(reductions,mark,strict=True))),
                            released_limit_reserve=str(sum(d * a * (1+FEE) for d,a in zip(reductions,limit,strict=True))),
                            released_regime_cash=str(sum(d * a * (1+FEE) for d,a in zip(reductions,prices,strict=True))),
                            accepted_buy_quantities={k:q for k,d,q in zip(ids,sent,cap,strict=True) if d>0},
                            accepted_risky=as_money(slacks[2]), accepted_name=as_money(min(slacks[3:3+n])))
            if bad is not None:
                alpha, cap, slacks, j = bad
                magnitudes = tuple(0 if kind == "initial" or a >= 0 else m for a, m in zip(cols[j], cap, strict=True))
                signed = [s * m for s, m in zip(side, magnitudes, strict=True)]
                observed = as_units(post_fill(nav, cash, held, mark, prices, signed))[j]
                check(observed == (origins[j] if kind == "initial" else slacks[j]) and observed < thresholds[j],
                      f"{label} {mode} infeasibility witness")
                args.update(first_bad=str(alpha), bad_constraint=keys[j], infeasible_fill={k:d for k,d in zip(ids,signed,strict=True) if d},
                            bad_slack=as_money(observed), required_slack=as_money(thresholds[j]))
            result[mode,tag] = args

    return result


def independent(root):
    data = read_inputs(root)
    control()
    blocks, limits = defaultdict(dict), defaultdict(dict)
    for row in data[HQ + "packets.csv"]:
        check(row["security_id"] not in blocks[key(row)], "duplicate packet line")
        blocks[key(row)][row["security_id"]] = row
    for row in data[HQ + "limits.csv"]:
        check(row["scenario"] not in limits[key(row)], "duplicate HQ scenario")
        limits[key(row)][row["scenario"]] = row
    states = {(r["model"], r["signal"]): r for r in data[N2]}
    check(len(states) == 36 and len(blocks) == 48 and set(blocks) == set(limits), "input scope changed")
    check(Counter(k[-1] for k in blocks) == {"archive": 36,"hold": 12}, "expected 36+12")
    results, counts, worst_B = [], defaultdict(Counter), {}
    for label, packet in sorted(blocks.items()):
        hq = limits[label]
        check(set(hq) == {"start","target","full_mark","box_mark","full_limit","box_limit"}, "expected six HQ scenarios")
        ids = sorted(packet)
        rows = [packet[k] for k in ids]
        held = [num(r["held"]) for r in rows]
        mark = [F(r["mark"]) for r in rows]
        raw = [num(r["raw"]) for r in rows]
        sent = [num(r["sent"]) for r in rows]
        N2_row = states[label[:2]]
        nav = F(N2_row["nav_usd"])
        eq = sum(h*p for h,p in zip(held,mark,strict=True))
        cash = nav - eq - F(N2_row["unsettled_usd"]) - F(N2_row["receivables_usd"])
        check(eq == F(N2_row["marked_equity_usd"]) and cash == F(N2_row["cash_usd"]), f"{label} N2 cash")
        lim = [quote(p, d) for p, d in zip(mark, sent, strict=True)]
        check(all((r["limit"] and F(r["limit"]) == a) if d else (not r["limit"])
                  for r, d, a in zip(rows,sent,lim,strict=True)), f"{label} limit ticks")
        raw_need, sent_need = reserve(mark, raw), reserve(mark, sent)
        scale = min(1, cash / raw_need) if raw_need else F(1)
        check([floor(d * scale) if d > 0 else d for d in raw] == sent, f"{label} reallocated cash wrongly")
        check(sent_need <= cash, f"{label} overspent settled cash")
        check(all((nav,cash,raw_need,sent_need) == tuple(F(row[k]) for k in ("nav_usd","cash_usd","raw_reserve_usd","sent_reserve_usd"))
                  for row in hq.values()), f"{label} HQ cash and reserve")
        if label[-1] == "archive":
            check(sent_need == F(N2_row["submitted_buy_reserve_usd"]), f"{label} N2 settled reserve")
            check(sum(d != 0 for d in sent) == num(N2_row["baseline_submitted_rows"]), f"{label} N2 order count")
        start = post_fill(nav,cash,held,mark,mark,[0] * len(ids))
        check_hq(start,hq["start"],ids,start)
        check_hq(post_fill(nav,cash,held,mark,mark,raw),hq["target"],ids,start)
        if label == ("B","2020-11-30","archive"):
            buys_only = [max(0,d) for d in sent]
            buy_mark = sum(d * p for d,p in zip(buys_only,mark,strict=True))
            after = post_fill(nav,cash,held,mark,mark,buys_only)
            check(after[2] == F("-21896.1554744"), "B 30.11 published witness")
            worst_B = {"start_nav":nav,"start_equity":eq,"start_cash":cash,"start_total_slack":start[2],
                       "start_tightest_name_slack":min(start[3:3+len(ids)]),"placed_limit_reserve":sent_need,
                       "marked_buy_only_notional":buy_mark,"buy_only_fee":buy_mark * FEE,"buy_only_post_nav":after[1],
                       "buy_only_post_equity":eq + buy_mark,"buy_only_total_slack":after[2],
                       "buy_only_fills":{k:d for k,d in zip(ids,buys_only,strict=True) if d},
                       "full_mark_total_slack":post_fill(nav,cash,held,mark,mark,sent)[2]}
        for (price, criterion), row in replay_case(label,nav,cash,ids,held,mark,lim,sent,start,hq).items():
            counts[".".join((label[-1],price,criterion))][row["status"]] += 1
            results.append(dict(model=label[0],signal=label[1],rule=label[2],price=price,criterion=criterion,**row))
    return {"worst_B":worst_B,"counts":counts,"rows":results,"case_mode_jumps":sum(r["points"] for r in results if r["criterion"]=="strict"),
            "source_sha256":PINS}


if __name__ == "__main__":
    result = independent(Path(sys.argv[1]))
    data = (json.dumps(result, indent=2, sort_keys=True, default=str) + "\n").encode()
    if "--summary" in sys.argv:
        collection = result["rows"]
        output = {"counts":result["counts"],"worst_B":result["worst_B"],"case_mode_jumps":result["case_mode_jumps"],
                  "full_log_sha256":sha256(data).hexdigest(),
                  "sales_only":[r for r in collection if r["status"]=="sales_only"],
                  "trim_first":[next(r for r in collection if r["status"]=="trim" and r["price"]==mode and r["criterion"]==tag)
                                for mode,tag in product(("mark","limit"),("strict","weak"))],
                  "worstB":[r for r in collection if (r["model"],r["signal"])==("B","2020-11-30")]}
        print(json.dumps(output,indent=2,sort_keys=True,default=str))
    else:
        sys.stdout.buffer.write(data)
