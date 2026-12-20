"""Independent S09-M5 audit. Run from repository root with Python 3.10+."""
import csv
import hashlib
import io
import json
import math
import struct
from collections import Counter
from decimal import Decimal, ROUND_CEILING, localcontext
from fractions import Fraction as Q
from pathlib import Path

ROOT = Path.cwd()
OUT = ROOT / "S09_M5"
FEE = Q(3, 10000)
GRID = 10**54
PINS = "8ac7cf47e597401c1af883dfdd5cf3905cd5deb8f0fd74c10e03a5067ce8e834"
PAIRS = {("H", "2019-12-31", "FE"): "ED", ("H", "2020-04-30", "CHRW"): "WMT"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def checked(path, sha):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == sha, path.name)
    return raw


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate key")
    return result


def rows(raw):
    return csv.DictReader(io.StringIO(raw.decode("utf-8")))


def ceil(n, d):
    return -((-n) // d)


def integers(fracs):
    d = math.lcm(*(x.denominator for x in fracs))
    return [int(x*d) for x in fracs], d


def exact_vectors(state, case):
    ids, other, pos = state["ids"], state["outside"], state["positions"]
    keys = ids + other
    require(len(ids) == len(set(ids)) == 16 and len(keys) == len(set(keys)) == len(pos)
            and set(pos) == set(keys) and ids == case["ids"], "missing exit or wrong universe")
    weights = [Q(pos[k]["held"]) * Q(pos[k]["price"]) / Q(state["nav_usd"]) for k in keys]
    if case["current"] == "binary64":
        weights = [Q.from_float(float(q)) for q in weights]
    require(weights == list(map(Q, case["current_weights"])), "current weights including exits")
    require(min(weights) >= 0 and 1-FEE*sum(weights) > 0, "zero endpoint")
    return weights[:16], sum(weights[16:], Q(0))


def possible(c, e, i, b, side, row):
    # For A >= 10b the expense A + f * minimum_turnover(A) is increasing.
    rest = c[:i] + c[i+1:]
    kept = min(7*b, sum(min(v, b) for v in rest))
    minimum = e + abs(c[i]-b) + sum(rest) - kept
    slack = 1 - 10*b - FEE*minimum
    require(minimum == Q(row["turnover_at_10b"]) and slack == Q(row["feasibility_slack"]),
            "minimum cost at boundary")
    if side == "down":
        require(slack >= 0, "cannot shrink optimum to lower boundary")
        return b > 0
    return slack >= 0


def turnover(c, e, y):
    return e + sum(abs(u-v) for u, v in zip(c, y))


def capital(c, e, y):
    a = 1-FEE*turnover(c, e, y)
    require(len(y) == 16 and min(y) >= 0 and 10*max(y) <= a and 5*sum(y) <= 4*a
            and a > 0, "infeasible point after all fees")
    return a


def matrix(data, case):
    raw = data["matrices"][case["rounding"]]
    require(len(raw) == 60 and all(len(r) == 16 for r in raw), "scenario count")
    source = b"".join(struct.pack("<16d", *r) for r in raw)
    require(hashlib.sha256(source).hexdigest() == case["sha256"], "scenario matrix digest")
    scale = max(v.as_integer_ratio()[1] for row in raw for v in row)
    return [[int(scale*v) for v in row] for row in raw], scale


def optimum_upper(case, r, scale):
    box = [tuple(map(Q, xs)) for xs in case["x_bounds"]]
    require(len(box) == 16 and all(0 <= l <= u for l, u in box), "weight intervals")
    a = Q(case["after_fee"][1])
    v, d = integers([a] + [q for p in box for q in p])
    top = [v[0]*scale+sum(coef*v[2*j+1+int(coef >= 0)] for j, coef in enumerate(line))
           for line in r]
    require(min(top) > 0, "optimal capital upper")
    return top, scale*d, math.prod(top)


def fee_gross(nums, den, a, r, scale):
    bottom = a.denominator*den*scale
    base = a.numerator*den*scale
    cash = [base+a.denominator*sum(k*n for k, n in zip(line, nums)) for line in r]
    require(min(cash) > 0, "nonpositive scenario")
    return cash, bottom


def product_bound(opt, pay):
    # Decimal(int) is exact. Divide outward before ln, then take the upper
    # neighbour of the correctly rounded result. One logarithm per portfolio.
    _, top_den, prod = opt
    cash, den = pay
    num = prod * den**60
    div = math.prod(cash) * top_den**60
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 82, ROUND_CEILING
        average = (Decimal(num)/Decimal(div)).ln().next_plus()/60
    return Q(average)


def cubic_ticks(opt, pay):
    # Independent integer numerator of z-z^2/2+z^3/3, z=p/q.
    top, top_den, _ = opt
    cash, den = pay
    acc = 0
    for g, k in zip(top, cash):
        q = top_den*k
        p = g*den - q
        acc += ceil(GRID*p*(6*q*q-3*p*q+2*p*p), 6*q*q*q)
    return ceil(acc, 60)


def inspect(vec, i, b, expected, direction, c, e, r, scale, opt):
    d, w = vec["den"], vec["nums"]
    require(type(d) is int and d > 0 and len(w) == 16 and all(type(n) is int for n in w),
            "vector shape")
    require(vec["direction"] == direction and w[i]*b.denominator == d*b.numerator,
            "wrong direction or off boundary")
    y = [Q(n, d) for n in w]
    a = capital(c, e, y)
    pay = fee_gross(w, d, a, r, scale)
    bound = product_bound(opt, pay)
    require(bound > 0, "nonpositive loss upper")
    require(bound <= expected, "true log bound exceeds published upper")
    require(cubic_ticks(opt, pay) == GRID*expected, "upper rounding or vector mismatch")
    return ceil(GRID*bound.numerator, bound.denominator), (10**12*min(pay[0]))//pay[1]


def geometry(state, case, i, c, lot):
    k = state["ids"][i]
    pos = state["positions"][k]
    d = Q(pos["price"])/Q(state["nav_usd"])
    require(Q(lot["price"]) == Q(pos["price"]) and int(lot["held"]) == pos["held"]
            and case["face"][i] == lot["face"], "M4 price, position or face")
    x, z = map(Q, case["x_bounds"][i])
    m = int(lot["quantity"])
    if lot["classification"] == "HOLD":
        require(m == pos["held"] > 0 and x <= c[i] <= z and Q(case["margin"][k]) > 0
                and (m-1)*d < c[i] < (m+1)*d, "invalid HOLD certificate")
        yield ("up" if c[i] < m*d else "down"), m*d, abs(c[i]-m*d)
    else:
        require(x//d == z//d == m >= 0, "M4 cell")
        yield "down", m*d, x-m*d
        yield "up", (m+1)*d, (m+1)*d-z


def flags(row, can, edge, exact_hold, side):
    target = "ZERO" if exact_hold else "BOUNDED" if can else "IMPOSSIBLE"
    attained = "NA" if not can else "YES" if side == "up" else "NO"
    require((row["status"], row["attained"]) == (target, attained), "attainment")
    if target == "BOUNDED":
        require(0 < Q(row["lower"]) <= Q(row["upper"]), "bounds reversed")
    elif target == "IMPOSSIBLE":
        require(row["lower"] == row["upper"] == "", "empty side has finite loss")
    else:
        require(Q(row["lower"]) == Q(row["upper"]) == 0, "zero infimum")
    if row["classification"] == "HOLD":
        if edge:
            require(row["cash_status"] == "ALREADY" and row["cash_attained"] == "YES"
                    and Q(row["cash_lower"]) == Q(row["cash_upper"]) == 0, "already below n")
        else:
            require(all(row["cash_"+s] == row[s] for s in ("status", "attained", "lower", "upper")),
                    "cash status")
    return target


def choose(trial, names, i):
    order = ["SINGLE"]+["PAIR:"+k for j, k in enumerate(names) if j != i]+["CURRENT"]
    require(set(order) == set(trial) and len(trial) == 17, "trial directions")
    ok = [k for k in order if trial[k] != "INFEASIBLE"]
    require(ok and all(Q(trial[k]) > 0 for k in ok), "missing upper trials")
    winner = min(ok, key=lambda k: Q(trial[k]))
    return winner, Q(trial[winner])


def review():
    manifest = json.loads(checked(OUT/"inputs.json", PINS))["files"]
    lots = unique([((row["model"], row["signal"], row["security_id"]), row)
                   for row in rows(checked(ROOT/"S09_M4/lots.csv", manifest["S09_M4/lots.csv"]))])
    require(len(lots) == 440, "lot coverage")
    lookup = {}
    for filename, types, count in (("trades.csv", {"BUY", "SELL"}, 1608), ("holds.csv", {"HOLD"}, 176)):
        records = list(rows((OUT/filename).read_bytes()))
        require(len(records) == count, "incomplete "+filename)
        for row in records:
            key = tuple(row[k] for k in ("model", "signal", "security_id", "rounding", "current", "side"))
            require(key not in lookup and row["classification"] in types, "queued key")
            lookup[key] = row
    require(len({v["row_id"] for v in lookup.values()}) == len(lookup), "repeated row ID")
    tests, report, counts = [], {}, Counter()

    def reject(name, fn, msg):
        if name in tests:
            return
        try:
            fn()
        except ValueError as ex:
            if str(ex) != msg:
                raise
            tests.append(name)
        else:
            raise ValueError("accepted mutation "+name)

    files = [p for p in manifest if p.startswith("S09_M4/certificates/")]
    require(len(files) == 24, "state count")
    for path in sorted(files):
        data = json.loads(checked(ROOT/path, manifest[path]))
        state = data["state"]
        book, day, names = state["model"], state["day"], state["tickers"]
        name = f"{book}_{day}.json"
        require(Path(path).name == name and len(names) == len(set(names)) == 16, "state identity")
        vectors = json.loads((OUT/"vectors"/name).read_bytes(), object_pairs_hook=unique)
        trials = json.loads((OUT/"trials"/name).read_bytes(), object_pairs_hook=unique)
        require(len(data["cases"]) == 4 and {(t["rounding"], t["current"]) for t in data["cases"]}
                == {(x, y) for x in ("separate", "once") for y in ("exact", "binary64")}, "four cases")
        for t in data["cases"]:
            require(t["status"] == "PASS", "M4 incomplete")
            c, e = exact_vectors(state, t)
            if e:
                counts["cases_with_exit"] += 1
                reject("omitted outside holding", lambda: exact_vectors(dict(state, outside=[]), t),
                       "missing exit or wrong universe")
                reject("omitted cost of one exit",
                       lambda: exact_vectors(state, dict(t, current_weights=t["current_weights"][:-1])),
                       "current weights including exits")
            if t["dependent_total"]:
                counts["dependent_cases"] += 1
                require(t["active_total"] and sum(k.startswith("upper") for k in t["face"]) == 8,
                        "dependent total structure")
            r, scale = matrix(data, t)
            opt = optimum_upper(t, r, scale)
            reject("zero capital", lambda: fee_gross([0]*16, 1, Q(0), r, scale), "nonpositive scenario")
            for i, sec in enumerate(state["ids"]):
                lot = lots[book, day, sec]
                typ = lot["classification"]
                if typ not in ("BUY", "SELL", "HOLD"):
                    continue
                for side, b, distance in geometry(state, t, i, c, lot):
                    row = lookup.pop((book, day, sec, t["rounding"], t["current"], side))
                    rid = row["row_id"]
                    require(names[i] == row["ticker"] == lot["ticker"] and typ == row["classification"]
                            and row["quantity"] == lot["quantity"] and b == Q(row["threshold"])
                            and distance == Q(row["distance"]), "money boundary")
                    edge = typ == "HOLD" and c[i] < b
                    exact_hold = typ == "HOLD" and c[i] == b
                    require(Q(row["price"]) == Q(lot["price"]) and row["face"] == lot["face"]
                            and Q(row["nav"]) == Q(state["nav_usd"]), "boundary denominator")
                    if typ == "HOLD":
                        require(int(row["mechanical"]) == c[i]//(Q(row["price"])/Q(row["nav"]))
                                and Q(row["signed_offset"]) == c[i]-b
                                and Q(row["margin"]) == Q(t["margin"][sec]), "HOLD split")
                    can = possible(c, e, i, b, side, row)
                    status = flags(row, can, edge, exact_hold, side)
                    counts[typ+"_"+side+"_"+status] += 1
                    if edge:
                        counts["already_below_cash"] += 1
                        reject("binary already below cash threshold",
                               lambda: flags(dict(row, cash_attained="NO"), can, edge, exact_hold, side),
                               "already below n")
                    if exact_hold:
                        reject("strict equality mistaken for attained zero",
                               lambda: flags(dict(row, attained="YES"), can, edge, exact_hold, side),
                               "attainment")
                    if status != "BOUNDED":
                        report[rid] = status
                        continue
                    if side == "down":
                        require(b > 0, "no inward path")
                        reject("strict lower edge as a minimum",
                               lambda: flags(dict(row, attained="YES"), can, edge, exact_hold, side),
                               "attainment")
                    else:
                        reject("closed upper edge as a limit only",
                               lambda: flags(dict(row, attained="NO"), can, edge, exact_hold, side),
                               "attainment")
                    trial = trials.pop(rid)
                    direction, upper = choose(trial, names, i)
                    require(direction == row["direction"] and upper == Q(row["upper"]), "trial minimum")
                    vec = vectors.pop(rid)
                    args = i, b, upper, direction, c, e, r, scale, opt
                    report[rid] = inspect(vec, *args)
                    counts["bounded_vectors"] += 1
                    counts["trials"] += len(trial)
                    counts["infeasible_trials"] += sum(v == "INFEASIBLE" for v in trial.values())
                    if t["dependent_total"]:
                        counts["dependent_vectors"] += 1
                    if e:
                        counts["vectors_with_exit"] += 1
                    reject("one coordinate changed",
                           lambda: inspect(dict(vec, nums=[v+(j == i) for j, v in enumerate(vec["nums"])]),
                                           *args), "wrong direction or off boundary")
                    reject("zero upper loss",
                           lambda: inspect(vec, i, b, Q(0), direction, c, e, r, scale, opt),
                           "true log bound exceeds published upper")
                    reject("upward rounding changed",
                           lambda: inspect(vec, i, b, upper+Q(1, GRID), direction, c, e, r, scale, opt),
                           "upper rounding or vector mismatch")
                    if "whole vector substituted" not in tests:
                        for other in vectors.values():
                            if vec["den"]*other["nums"][i] != other["den"]*vec["nums"][i]:
                                reject("whole vector substituted",
                                       lambda: inspect(dict(other, direction=direction), *args),
                                       "wrong direction or off boundary")
                                break
                    companion = PAIRS.get((book, day, names[i]))
                    if companion:
                        pair = vectors.pop(rid+"_pair")
                        label = "PAIR:"+companion
                        pair_bound = Q(pair["upper"])
                        j = names.index(companion)
                        require(t["face"][i] == t["face"][j] == "buy" and
                                upper <= pair_bound == Q(trial[label]) == Q(row["pair_upper"]), "pair comparison")
                        start = [Q(xs[0]) for xs in t["x_bounds"]]
                        end = [Q(n, pair["den"]) for n in pair["nums"]]
                        require(all(c[k] < min(start[k], end[k]) for k in (i, j))
                                and all(start[k] == end[k] for k in range(16) if k not in (i, j))
                                and sum(start) == sum(end) and turnover(c, e, start) == turnover(c, e, end),
                                "pair not a transfer between purchases")
                        report[rid+"_pair"] = inspect(pair, i, b, pair_bound, label, c, e, r, scale, opt)
                        counts["independent_pair_checks"] += 1
                        w = [Q(state["positions"][k]["archived_weight"]) for k in state["ids"]]
                        if names[i] == "CHRW":
                            reject("omitted exit from April fee at stored vector",
                                   lambda: inspect(vec, i, b, upper, direction, c, Q(0), r, scale, opt),
                                   "nonpositive loss upper")
                            reject("infeasible April archive", lambda: capital(c, e, w),
                                   "infeasible point after all fees")
                            a = 1-FEE*turnover(c, e, w)
                            require(5*sum(w) > 4*a and 10*w[names.index("INCY")] > a, "April excess")
                        else:
                            capital(c, e, w)
        require(not vectors and not trials, "unused vectors or trials")
    require(not lookup and counts["independent_pair_checks"] == 16
            and counts["dependent_cases"] == 20 and len(tests) == 13,
            "incomplete coverage")
    return {"status": "PASS", "counts": dict(counts), "rejected": sorted(tests),
            "columns": ["log_product_upper_ticks_1e-54", "min_G_y_floor_ticks_1e-12"], "rows": report}


if __name__ == "__main__":
    print(json.dumps(review(), sort_keys=True, separators=(",", ":")))
