"""Independent exact check of the four R16 certificates at the saved January decision"""

import csv
import gzip
import json
import struct
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Context, Decimal as D, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

import pyarrow.parquet as pq

DAY, ORIGIN = "2020-01-31", "2019-12-31"
HQ = "research/hq_reviews/r16/"
STORE = "research/mop_dynamic_policy/"
QUOTES = "research/data_foundation/s04/development_daily_paths.parquet"
EVENTS = "research/data_foundation/s04/development_path_events.parquet"
CORRECTIONS = "research/stages/s04/close_acceptance/dividend_corrections.parquet"
REFERENCES = "research/stage_close/s04_causal/nominal_signal_marks.parquet"
CALENDAR = "data/release_v1/market_inputs/sessions.csv"
RULE = "research/stages/s04/joint_2020_r5/protocol.json"
BASELINE = STORE + "nominal_backtest/result.json"
RANKS = STORE + "monthly_rank_tape/result.json"
FORECAST = STORE + "nominal_forecast_tape/result.json"
FEE, CAP, TOP = Q(3, 10000), Q(4, 5), Q(1, 10)
STAY = {"PAYX", "PEP", "RSG", "VZ"}
UPPER = {"DGX", "SYY"}
FREE = {"DTE", "FE", "JNJ", "KMB", "WMT"}
PINS = """0d452023f1d2dc6af0c342fcf69de00c7c3f1eb5050cecc12a78302b98c3b655  data/release_v1/market_inputs/sessions.csv
99873c97ceb3b88ba49b83c26ba9443a7ad805855af1d8bc84bc813a41ec0e9d  research/mop_dynamic_policy/nominal_backtest/result.json
66a6643cf7c0ae220ce9aa29f9182efcd45486a093e8d5cc2ae1d753c09d58f1  research/mop_dynamic_policy/monthly_rank_tape/result.json
4f5c5d5d46985fbc1a904326941790dad72a15374f266644cca5833857b3f05d  research/mop_dynamic_policy/nominal_forecast_tape/result.json
262b3d0b4e4c7d841e4f290315a5fff1f7e18a58cb87854d17dd4f9efa772e4e  research/stage_close/s04_causal/nominal_signal_marks.parquet
e997e112023fa8bd402d964c39ed833775eb96c6ddcc4ff3c346d2526169574c  research/data_foundation/s04/development_daily_paths.parquet
24b3bbbd1af40d7767f9c3721b8045fe78c9287c1fef4f897899675dabca6026  research/data_foundation/s04/development_path_events.parquet
5d34d2c9d20304295b551ca5d6ecfec40f1de262a6c7d8572879c056587db027  research/stages/s04/close_acceptance/dividend_corrections.parquet
0e316bf4f8f8b2d9c4f67170bf05df73d9bdd02d4f37091be5a1fafb46a57b2e  research/stages/s04/cash_continuity/exits/continuation_events.csv
a100f8294f25c5409beba9688dac8bc9ca21797bf4f5a223f652680b949f4ed2  research/stages/s04/cash_continuity/exits/continuation_marks.csv
c0d558da5e4304aa1bcb331b8f32ed91e18961d9c53f0cb7589753be496da508  research/stages/s04/cash_continuity/split_terms.csv
8e4a57b4b4831f7ffc01c4a76d8e77cfdb627d8990b56ec062fcc0d22cf507ba  research/stages/s04/cash_continuity/cash_overlay.csv
9b5421beebb55034d621ebd44336b5407fee25e39a746236bf5e128c7401cee6  research/stages/s04/evidence_r3/cash/cash_overlay.csv
9388f563ffee54239262c863856ca2f4be87ed49d0244f424f62d7a11f1c27c5  research/stages/s04/evidence_r3/market/xel_mark_overlay.csv
5b96464fbde615b27f7ff5f23a96e37a6ecd766d3d884b8782493ee7cf781d12  research/stages/s04/close_acceptance/terminal/s04_nonterminal_bar_gaps.csv
e0560ae49f8c112903ed622962f9c7546f61a1df8e843d094a56266213d80d88  research/stages/s04/joint_2020_r5/protocol.json
6302a7fed09fe32522ba7ca6ac9105dc8c7628c441ac0c0f69a9f4a5458cb931  tools/s09/conditional_path_2020.py
250e59afb3df0cf0342e3c62bf92f9f6e6cc477166aab17aae77eb1c36ddfa1d  tools/s07/allocation.py
93b2f5e67ce149022ec625de34aaa30ea72dc81fed6f976eba42db75bd49123b  research/mop_dynamic_policy/scenarios.py
f7b934af6c7ff26dd6773a8e1fa50d04f29369c77c8f41e64378dc10e56b113a  research/hq_reviews/r16/inputs.json
9fd35c5f05b963af186729ba97266c60fdc8b2bf4f36ad5a750417c9f436f56b  research/hq_reviews/r16/PROTOCOL.md
42eb1333f51d65ecb0bdf0ba5901581399f313a5ba20f0ff1390c334d7b7e049  research/hq_reviews/r16/M2_work/run/identity.json
b3633c97fbdd7b78a412f091de9666a7222c9d93424cf8a65feb9ceaa9ddcd7e  research/hq_reviews/r16/M2_work/identity.json.gz"""


def demand(condition, message):
    if not condition:
        raise ValueError(message)


def verify_inputs(root):
    for line in PINS.splitlines():
        expected, file = line.split("  ", 1)
        demand(sha256((root / file).read_bytes()).hexdigest() == expected, f"Source mismatch: {file}")


def read_json(root, file):
    return json.loads((root / file).read_bytes())


def rows(root, file, keys, columns=None):
    return pq.read_table(root / file, columns=columns, filters=keys, use_threads=False).to_pylist()


def date(value):
    return value.isoformat()[:10] if hasattr(value, "isoformat") else value


def calendar_rows(root, file, field="date"):
    with (root / file).open(encoding="utf-8-sig", newline="") as stream:
        return [r for r in csv.DictReader(stream) if ORIGIN <= r[field] <= DAY]


def event_index(rows):
    indexed = {}
    for r in rows:
        key = date(r["date"]), r["security_id"], date(r["signal_date"])
        demand(key not in indexed, f"Duplicate dated event: {key}")
        indexed[key] = r
    return indexed


def reconstruct(root, book, universe):
    fills = defaultdict(list)
    for session, issue, quantity, price, fee in book["fills"]:
        if ORIGIN <= session < DAY:
            fills[session].append((issue, Q(quantity), Q(price), Q(fee)))
    keys = sorted({issue for batch in fills.values() for issue, _, _, _ in batch})
    limit = datetime.fromisoformat(DAY)
    scope = [("date", ">=", datetime.fromisoformat(ORIGIN)), ("date", "<=", limit),
             ("security_id", "in", keys)]
    marks = {}
    reduced = rows(root, QUOTES, scope,
                   ["security_id", "signal_date", "date", "nominal_close_candidate_usd", "basis_failure"])
    for row in sorted(reduced, key=lambda x: x["signal_date"]):
        day, issue, anchor = date(row["date"]), row["security_id"], date(row["signal_date"])
        demand(anchor < day and ((day, issue) not in marks or marks[(day, issue)][0] < anchor),
               f"Unavailable or repeated price anchor: {day} {issue}")
        marks[day, issue] = (anchor, row["nominal_close_candidate_usd"], row["basis_failure"])
    events = event_index(rows(root, EVENTS, scope, ["security_id", "signal_date", "date", "cash_usd",
                       "payable_on", "cash_failure", "basis_failure", "split_ratio"]))
    corrected = event_index(rows(root, CORRECTIONS, scope, ["security_id", "signal_date", "date", "cash_usd",
                           "payable_on", "cash_failure", "basis_failure", "split_ratio"]))
    for key, corrected_event in corrected.items():
        demand(key in events and events[key]["cash_failure"], "Dividend correction has no source event")
        events[key] = corrected_event
    for extra in (
        "research/stages/s04/cash_continuity/exits/continuation_events.csv",
        "research/stages/s04/cash_continuity/exits/continuation_marks.csv",
        "research/stages/s04/evidence_r3/market/xel_mark_overlay.csv",
    ):
        demand(not any(r["security_id"] in keys for r in calendar_rows(root, extra)), f"Relevant overlay: {extra}")
    for extra in (
        "research/stages/s04/cash_continuity/cash_overlay.csv",
        "research/stages/s04/evidence_r3/cash/cash_overlay.csv",
    ):
        demand(not any(r["security_id"] in keys and r["date"] > ORIGIN for r in calendar_rows(root, extra)),
               f"Relevant cash evidence after empty opening signal: {extra}")
    demand(not calendar_rows(root, "research/stages/s04/cash_continuity/split_terms.csv", "event_date"),
           "Relevant split restoration")
    settings = read_json(root, RULE)
    cap, band = Q(settings["initial_capital_usd"]), Q(settings["limit_band"])
    demand(Q(settings["commission_bps_per_side"])/10000 == FEE and Q(settings["cash_interest_rate"]) == 0,
           "Historical funding rule changed")
    balance = cap
    daily = {r["date"]: r for r in book["daily"] if ORIGIN <= r["date"] <= DAY}
    schedule = [r["session_date"] for r in calendar_rows(root, CALENDAR, "session_date")]
    demand(len(schedule) == len(daily) == 22 and set(daily) == set(schedule), "January calendar mismatch")
    held, receivables, claims = {}, {}, []
    for day in schedule:
        for issue, opening in held.items():
            anchor = marks[day, issue][0]
            event = events.get((day, issue, anchor))
            if event is None:
                continue
            demand(not event["cash_failure"] and not event["basis_failure"] and Q(str(event["split_ratio"])) == 1,
                   f"Unresolved January action on holding {issue}")
            if event["cash_usd"]:
                payment = date(event["payable_on"])
                amount = Q(str(event["cash_usd"])) * opening
                demand(payment >= day, "A dividend release precedes entitlement")
                receivables[day, issue] = payment, amount
                claims.append([day, issue, payment, str(amount)])
        for issue, quantity, price, fee in fills[day]:
            demand(quantity > 0 and quantity * price * FEE == fee, "January pre-decision fill mismatch")
            held[issue] = held.get(issue, Q(0)) + quantity
            balance -= quantity * price + fee
        for key, (payable, amount) in list(receivables.items()):
            if payable <= day:
                balance += amount
                del receivables[key]
        prices = {}
        for issue in held:
            _, value, basis_error = marks[day, issue]
            demand(value is not None and not basis_error, f"No live close: {day} {issue}")
            prices[issue] = Q(str(value))
        equity = sum(held[i] * prices[i] for i in held)
        rights = sum(v[1] for v in receivables.values())
        nav = balance + rights + equity
        saved = daily[day]
        demand(
            (balance, 0, rights, nav, equity) == tuple(
                Q(saved[k]) for k in ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd",
                                      "nav_usd", "marked_positions_usd")
            ) and (len(held), len(receivables)) == (saved["position_count"], saved["receivable_count"]),
            f"Daily monetary state mismatch on {day}",
        )
    before = book["signals"][DAY]
    demand(held == {issue: Q(q) for issue, q in before["positions"].items()} and
           (balance, 0, rights, nav) == tuple(Q(before[k]) for k in ("settled_cash_usd", "unsettled_sales_usd",
                                                                 "dividend_receivables_usd", "nav_usd")),
           "January signal state mismatch")
    signal = rows(root, REFERENCES, [("signal_date", "=", limit), ("security_id", "in", list(universe)),
                 ("nominal_mark_admitted", "=", True)], ["security_id", "close_nominal_candidate_usd"])
    reference = {r["security_id"]: Q(str(r["close_nominal_candidate_usd"])) for r in signal}
    demand(reference.keys() == set(universe) and len(reference) == len(signal), "Incomplete signal-reference map")
    return held, prices, reference | prices, nav, balance, rights, equity, band, claims, sum(map(len, fills.values()))


def interpolate(row, forecasts, combined):
    result = []
    knots = (0., .05, .5, .95, 1.)
    for position, (lo, med, hi) in zip(row, forecasts, strict=True):
        values = (max(-1., lo - (med-lo)/6), lo, med, hi, hi+(hi-med)/6)
        if position in knots:
            result.append(values[knots.index(position)])
            continue
        index = next(j for j in range(4) if knots[j] < position < knots[j+1])
        slope = (values[index+1]-values[index])/(knots[index+1]-knots[index])
        increment = position-knots[index]
        initial = values[index]
        result.append(float(Q(slope)*Q(increment)+Q(initial)) if combined else initial+slope*increment)
    return result


def argument_hash(matrix, current, n, outside):
    def packed(values, shape=None):
        return "<f8", shape or (len(values),), struct.pack(f"<{len(values)}d", *values)
    extend = [value for row in matrix for value in row + [min(row)] * outside]
    state = ("markowitz", packed(extend, (60, n+outside)), packed([1/60]*60), packed([.1]*n+[0.]*outside),
             packed(list(map(float, current))), 3., .0003, .8)
    return sha256(repr(state).encode()).hexdigest()


def dot(xs, ys):
    return sum(x*y for x, y in zip(xs, ys, strict=True))


def solve(matrix, rhs):
    a = [row + [value] for row, value in zip(matrix, rhs, strict=True)]
    n = len(a)
    for j in range(n):
        k = next((i for i in range(j, n) if a[i][j]), None)
        demand(k is not None, "Fixed face linear system is singular")
        a[j], a[k] = a[k], a[j]
        for i in range(j+1, n):
            ratio = a[i][j] / a[j][j]
            if ratio:
                a[i][j:] = [x - ratio*y for x, y in zip(a[i][j:], a[j][j:], strict=True)]
    x = [Q(0)]*n
    for j in range(n-1, -1, -1):
        x[j] = (a[j][-1] - dot(a[j][j+1:n], x[j+1:])) / a[j][j]
    return x


def positive_covariance(cov):
    a = [row.copy() for row in cov]
    pivots = []
    for j in range(len(a)):
        v = a[j][j]
        demand(v > 0, "Covariance is not strictly positive definite")
        pivots.append(v)
        for i in range(j+1, len(a)):
            for k in range(j+1, len(a)):
                a[i][k] -= a[i][j]*a[j][k]/v
    return pivots


def hold_relation(residue, width):
    return "interior_hold" if abs(residue)<width else (
        "subgradient_boundary" if abs(residue)==width else "unverified_hold"
    )


def certificate(matrix, symbols, current, outside):
    cols = [list(map(Q, col)) for col in zip(*matrix, strict=True)]
    n = len(symbols)
    mu = [sum(col)/60 for col in cols]
    cov = [[dot(x, y)/60 - a*b for y, b in zip(cols, mu, strict=True)]
           for x,a in zip(cols, mu, strict=True)]
    pivots = positive_covariance(cov)
    move = [i for i, t in enumerate(symbols) if t in FREE | UPPER]
    cap_indices = [i for i, t in enumerate(symbols) if t in UPPER]
    hold = [i for i, t in enumerate(symbols) if t in STAY]
    zeros = sorted(set(range(n)) - set(move) - set(hold))
    offset, dual_start = len(move), len(move)+1
    length = offset+1+len(cap_indices)

    def decode(z):
        weight = [Q(0)]*n
        dual = [Q(0)]*n
        for index, value in zip(move, z[:offset], strict=True):
            weight[index] = value
        for index, multiplier in zip(cap_indices, z[dual_start:], strict=True):
            dual[index] = multiplier
        for i in hold:
            weight[i] = current[i]
        lam = z[offset]
        fee_width = FEE*(1+CAP*lam+TOP*sum(dual))
        turnover_affine = sum(weight[i]-current[i] for i in move)+outside
        funding = 1-FEE*turnover_affine
        return weight, dual, lam, fee_width, funding

    def residuals(z):
        weight, dual, lam, width, funding = decode(z)
        stationarity = [mu[i] - 3*dot(cov[i],weight) - lam - dual[i] - width for i in move]
        return stationarity+[sum(weight)-CAP*funding]+[weight[i]-TOP*funding for i in cap_indices]

    constant = residuals([Q(0)]*length)
    columns = [
        [y-x for x,y in zip(constant, residuals([Q(j==k) for j in range(length)]), strict=True)]
        for k in range(length)
    ]
    system = [list(row) for row in zip(*columns, strict=True)]
    solution = solve(system, [-x for x in constant])
    demand(all(x==0 for x in residuals(solution)), "Linear equalities are not certified")
    weights, beta, lam, width, after = decode(solution)
    demand(min(current)>=0 and outside>=0 and sum(current)+outside<=1,
           "Predecision weights are not long-only and funded")
    actual_turnover = sum(abs(w-c) for w,c in zip(weights,current,strict=True))+outside
    demand(after>0 and after == 1-FEE*actual_turnover and sum(weights)==CAP*after and lam>0,
           "Turnover, capital, active risk or its dual does not agree")
    demand(all(weights[i]>current[i] for i in move) and all(weights[i]==current[i]>0 for i in hold) and
           all(weights[i]==current[i]==0 for i in zeros), "Nominal buy, hold or zero face does not agree")
    demand(all(weights[i]==TOP*after and beta[i]>0 if i in cap_indices else weights[i]<TOP*after and beta[i]==0
               for i in range(n)), "Active or slack per-name constraint does not agree")
    values = [after+dot(weights,map(Q,row)) for row in matrix]
    demand(min(values)>Q(1,10**9), "Scenario min-gross constraint is not inactive")
    derivative = [mu[i]-3*dot(cov[i],weights)-lam-beta[i] for i in range(n)]
    margin = {symbols[i]: width-abs(derivative[i]) for i in hold}
    demand(all(hold_relation(derivative[i],width)=="interior_hold" for i in hold) and
           all(derivative[i]==width for i in move) and all(derivative[i]<=width for i in zeros),
           "Subgradients or nonnegative lower multipliers do not agree")
    demand(hold_relation(width,width)==hold_relation(-width,width)=="subgradient_boundary",
           "Endpoint is incorrectly treated as strict interior")
    return weights, after, {
        "risky_dual":float(lam), "name_dual": {symbols[i]: float(beta[i]) for i in cap_indices},
        "fee_subgradient_half_width":float(width), "holding_margin":{t:float(v) for t,v in margin.items()},
        "lower_dual_min":float(min(width-derivative[i] for i in zeros)),
        "after_fee":float(after), "minimum_gross":float(min(values)), "positive_covariance_pivots":len(pivots),
        "smallest_covariance_pivot":float(min(pivots)), "exact_equations":length,
        "minimum_holding_margin_sha256":sha256(str(min(margin.values())).encode()).hexdigest(),
    }


def decimal(q):
    return D(q.numerator)/D(q.denominator)


def form_orders(target, exact, held, prices, nav, cash, band):
    raw, sells, buys = {}, [], []
    with localcontext(Context(prec=40, rounding=ROUND_HALF_EVEN)):
        for issue in sorted(prices):
            quote = prices[issue]
            free = held.get(issue,Q(0))
            value = target.get(issue,Q(0) if exact else D(0))
            units = int(nav*value/quote) if exact else int(decimal(nav)*value/decimal(quote))
            quantity = units-free
            raw[issue] = int(quantity)
            if quantity<0:
                sells.append((issue,int(quantity),str((decimal(quote)*(1-decimal(band))).quantize(D(".01"),rounding=ROUND_CEILING))))
            elif quantity>0:
                buys.append((issue,int(quantity),str((decimal(quote)*(1+decimal(band))).quantize(D(".01"),rounding=ROUND_FLOOR))))
        used = sum((D(q)*D(limit)*(1+decimal(FEE)) for _,q,limit in buys),D(0))
        scale = min(D(1),decimal(cash)/used) if used else D(1)
        reduced = [(issue,int(q*scale),limit) for issue,q,limit in buys if int(q*scale)]
    return raw, sells+reduced, str(used), str(scale)


def normalized(rows):
    return [(issue,int(D(quantity)),str(D(limit).quantize(D(".01")))) for issue,quantity,limit in rows]


def changes(left, right, tickers):
    lhs, rhs = ({i:(q,p) for i,q,p in seq} for seq in (left,right))
    return {tickers.get(i,i):[lhs.get(i),rhs.get(i)] for i in sorted(lhs.keys()|rhs.keys()) if lhs.get(i)!=rhs.get(i)}


def run(root):
    verify_inputs(root)
    book = read_json(root,BASELINE)["branches"]["markowitz_standard"]
    rank = read_json(root,RANKS)["signals"][DAY]
    forecast = read_json(root,FORECAST)["signals"][DAY]
    ids = rank["ids"]
    symbols = rank["tickers"]
    demand(ids==forecast["ids"] and len(set(ids))==len(set(symbols))==16 and
           rank["matched"]==len(rank["ranks"])==60 and rank["probability_per_row"]==1/60 and
           forecast["last_train_exit"]<DAY and all(row[-1]<DAY for row in rank["complete_intervals"]),
           "Saved January law or causality mismatch")
    held, held_prices, marks, nav, cash, rights, equity, band, claims, fill_count = reconstruct(root,book,ids)
    extra = sorted(held.keys()-set(ids))
    current = [held.get(issue,Q(0))*marks[issue]/nav for issue in ids+extra]
    machine = [Q.from_float(float(w)) for w in current]
    variants = {name:[interpolate(row,forecast["forecasts"]["history"],combined) for row in rank["ranks"]]
                for name,combined in (("separate",False),("once",True))}
    control = read_json(root,HQ+"inputs.json")
    m2 = read_json(root,HQ+"M2_work/run/identity.json")
    tape = json.loads(gzip.decompress((root/(HQ+"M2_work/identity.json.gz")).read_bytes()))
    demand(tape["study"][DAY] == [ids,[1/60]*60,variants["separate"]], "Published M2 scenario law differs")
    expected = control["first_inputs"][DAY]
    found = argument_hash(variants["separate"],current,len(ids),len(extra))
    demand(expected==found and len(extra)==4 and len(held)==11,"January argument or holdings mismatch")
    before = book["signals"][DAY]
    through_day = [row for row in book["daily"] if ORIGIN<=row["date"]<=DAY]
    demand(through_day==[row for row in m2["daily"] if ORIGIN<=row["date"]<=DAY], "M2 January prefix differs")
    m2_state = m2["signals"][DAY]
    for k in ("positions","settled_cash_usd","unsettled_sales_usd","nav_usd","dividend_receivables_usd"):
        demand(before[k]==m2_state[k],f"January shared state differs: {k}")
    ticker = dict(zip(ids,symbols,strict=True))
    archive_weights = {issue:D(weight) for issue,weight in before["targets"].items()}
    reference_order = normalized(next(batch for stamp,_,batch in book["submitted"] if stamp==DAY))
    m2_order = normalized(next(batch for stamp,_,batch in m2["submitted"] if stamp==DAY))
    original = form_orders(archive_weights,False,held,marks,nav,cash,band)
    demand(original[1]==reference_order==normalized(before["full_local_orders"]), "Archived package does not replay")
    m2_result = form_orders({i:D(w) for i,w in m2_state["targets"].items()},False,held,marks,nav,cash,band)
    demand(m2_result[1]==m2_order,"M2 saved package does not replay")
    moves_for_wrong_price = held[ids[symbols.index("PEP")]] * Q(1,100)
    demand(cash+rights+equity+moves_for_wrong_price!=nav, "Wrong held price must break state valuation")
    checks, transitions = {}, {}
    for law,matrix in variants.items():
        for label,representations in (("exact",current),("binary64",machine)):
            outside = sum(representations[len(ids):])
            demand(outside>0 and all(representations[len(ids):]), "Four forced exits must enter turnover")
            vector, after, proof = certificate(matrix,symbols,representations[:len(ids)],outside)
            checked_weights = dict(zip(ids,vector,strict=True))
            ideal = form_orders(checked_weights,True,held,marks,nav,cash,band)
            nearest = form_orders({i:D(str(float(w))) for i,w in checked_weights.items()},False,held,marks,nav,cash,band)
            variant = law+"/"+label
            submitted = {name:dict((i,q) for i,q,_ in result[1]) for name,result in
                         (("ideal",ideal),("nearest_string",nearest),("archive",original),("m2",m2_result))}
            transitions[variant] = {ticker[i]: {
                "held":int(held[i]), "price":str(held_prices[i]), "account_weight":str(current[j]),
                "binary_roundtrip_weight":str(float(current[j])), "archive_weight":str(archive_weights[i]),
                "raw_delta":{"ideal":ideal[0][i], "nearest_string":nearest[0][i],
                             "archive":original[0][i],"m2":m2_result[0][i]},
                "submitted_delta":{name:d.get(i,0) for name,d in submitted.items()}
            } for j,i in enumerate(ids) if ticker[i] in STAY}
            proof["package_changes_relative_to_archive"] = {
                "exact_target_fraction":changes(original[1],ideal[1],ticker),
                "nearest_binary64_through_string":changes(original[1],nearest[1],ticker),
            }
            proof["purchase_reserve_and_scale"] = {
                "archive":original[2:], "exact_target_fraction":ideal[2:], "nearest_string":nearest[2:],
            }
            proof["exit_turnover"] = float(outside)
            capital_without_exit = after + FEE*representations[len(ids)]
            demand(CAP*capital_without_exit > sum(vector), "Removing an exit must break risky complementarity")
            pressure = CAP*capital_without_exit - sum(vector)
            proof["risky_slack_if_first_exit_erased"] = float(pressure)
            checks[variant] = proof
    diffs = [abs(a-b) for lhs,rhs in zip(variants["separate"],variants["once"],strict=True)
             for a,b in zip(lhs,rhs,strict=True)]
    return {
        "signal":DAY,"retained_positions":len(held),"reconstructed_daily_closes":len(through_day),
        "prefix_fills":fill_count, "nav_usd_exact":str(nav), "cash_usd_exact":str(cash),
        "receivables_usd_exact":str(rights), "marked_equity_usd_exact":str(equity),
        "dividend_claims":claims, "forced_exit_ids":extra, "wrong_mark_nav_delta_usd":str(moves_for_wrong_price),
        "separate_argument_sha256":found,"once_argument_sha256":argument_hash(variants["once"],current,len(ids),len(extra)),
        "interpolation_values_changed":sum(d!=0 for d in diffs),"max_interpolation_difference":max(diffs),
        "certificates":checks,"holds_and_orders":transitions,"original_order_lines":len(reference_order),
        "archive_m2_order_changes":changes(reference_order,m2_order,ticker),
        "note":"exact fixed face, 4 January combinations, no engine/optimizer, no later decisions"
    }


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions for the independent check")
    print(json.dumps(run(Path(sys.argv[1]).resolve()), sort_keys=True, indent=2))
