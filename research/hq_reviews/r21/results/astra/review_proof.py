"""Independent R21 Kelly audit. No optimizer, author imports, or archive targets."""
import csv
import hashlib
import json
import struct
import sys
from copy import deepcopy
from datetime import date
from fractions import Fraction as Q
from pathlib import Path

FEE, V, U = Q(3, 10000), Q(4, 5), Q(1, 10)
GRID, RHO = 10**50, Q(1, 10**18)
DATES = ("2019-12-31", "2020-01-31")
MODELS = {"H": "history", "B": "boosted_market"}
MODES = tuple((alg, rep) for alg in ("separate", "once") for rep in ("exact", "binary64"))


def need(ok, what):
    if not ok:
        raise ValueError(what)


def csv_rows(file):
    with file.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def lower(x):
    return Q((x*GRID)//1, GRID)


def upper(x):
    return -lower(-x)


def interval(raw):
    a, b = map(Q, raw)
    need(a <= b, "reversed interval")
    return a, b


def check_bounds(raw, a, b, label):
    l, h = interval(raw)
    need(a <= b and h >= a and b >= l, label)
    return l, h


def binary(x):
    return Q.from_float(float(x))


def interpolate(x, values, once):
    # Round every elementary operation, including the two edge slopes.
    x = Q(x)
    a, b, c = map(Q, values)
    need(0 <= x <= 1 and -1 <= a <= b <= c, "rank or return scale")
    knots = list(map(Q, (0, 0.05, 0.5, 0.95, 1)))
    ys = (max(Q(-1), binary(a-binary(binary(b-a)/6))), a, b, c,
          binary(c+binary(binary(c-b)/6)))
    if x in knots:
        return ys[knots.index(x)]
    j = sum(x > k for k in knots)-1
    slope = binary(binary(ys[j+1]-ys[j])/binary(knots[j+1]-knots[j]))
    product = slope*binary(x-knots[j])
    return binary(ys[j]+(product if once else binary(product)))


def matrix_rank(rows):
    # Full rank of [1, R] mod p proves rank of the differences over Q.
    p = 2147483647
    a = [[1]+[x.numerator*pow(x.denominator, -1, p) % p for x in row] for row in rows]
    for j in range(17):
        pick = next((i for i in range(j, 60) if a[i][j]), None)
        need(pick is not None, "rank not certified")
        a[j], a[pick] = a[pick], a[j]
        inv = pow(a[j][j], -1, p)
        for i in range(j+1, 60):
            step = a[i][j]*inv % p
            a[i] = [(x-step*y) % p for x, y in zip(a[i], a[j])]
    return 17


def scenarios(fc, name, day, ids, alg):
    train = fc["training_dates"]
    spans = fc["intervals"]
    need(day == fc["signal"] and ids == fc["ids"] and set(fc["forecasts"]) == {name},
         "wrong forecast")
    need(train[0] <= train[1] < fc["last_train_exit"] < day, "training cutoff")
    need(len(spans) == len(fc["ranks"]) == 60 and Q(fc["weight"]) == Q(1, 60), "mass")
    need([a for a, b, c in spans] == sorted(set(a for a, b, c in spans)) and
         all(a < b < c < day for a, b, c in spans), "rank dates")
    for d in [day, *train, fc["last_train_exit"]] + [d for span in spans for d in span]:
        need(date.fromisoformat(d).isoformat() == d, "ISO date")
    q = fc["forecasts"][name]
    need(len(q) == 16 and all(len(r) == 16 for r in fc["ranks"]), "rank dimensions")
    r = [[interpolate(u, values, alg == "once") for u, values in zip(row, q)]
         for row in fc["ranks"]]
    need(min(map(min, r)) >= -1, "negative gross")
    raw = b"".join(struct.pack("<d", float(x)) for row in r for x in row)
    return r, hashlib.sha256(raw).hexdigest(), matrix_rank(r)


def invert(matrix):
    # Exact inverse of a rational approximation of the bordered derivative.
    n = len(matrix)
    a = [row[:] + [Q(i == j) for j in range(n)] for i, row in enumerate(matrix)]
    for j in range(n):
        best = max(range(j, n), key=lambda i: abs(a[i][j]))
        a[j], a[best] = a[best], a[j]
        p = a[j][j]
        need(p, "singular derivative")
        a[j] = [x/p for x in a[j]]
        for k in range(n):
            if k != j:
                a[k] = [b-a[k][j]*v for b, v in zip(a[k], a[j])]
    return [row[n:] for row in a]


def dot(x, y):
    return sum(a*b for a, b in zip(x, y))


def average(values):
    return sum(lower(x) for x in values)/60


def inclusion(r, cap, free, center):
    # F = (g_i - nu, sum x - 0.8*A), with ALL interior weights and nu independent.
    gross = [cap+dot(row, center) for row in r]
    scale = max(abs(z) for row in r for z in row)
    n = len(free)
    drift = n*RHO*scale
    floor_g = min(gross)-drift
    need(floor_g > 0, "positive scenario capital")
    q = average(1/x for x in gross)
    g = [average(row[i]/v for row, v in zip(r, gross)) for i in range(16)]
    err = Q(1, GRID)+drift*max(1, scale)/floor_g**2
    if not n:
        need(sum(center) == V*cap, "dependent total")
        return q, g, err, floor_g, Q(0), Q(0), None
    nu = g[free[-1]]
    residual = [g[i]-nu for i in free]+[sum(center)-V*cap]
    jac = [[average(-row[i]*row[j]/(v*v) for row, v in zip(r, gross))
            for j in free]+[Q(-1)] for i in free]
    jac.append([Q(1)]*n+[Q(0)])
    inverse = invert(jac)
    norm = max(sum(map(abs, row)) for row in inverse)
    defect = max(abs(dot(row, residual)) for row in inverse)+norm/GRID
    lip = norm*n*(2*scale**2*drift/floor_g**3+Q(1, GRID))
    need(lip < 1 and defect+lip*RHO < RHO, "bordered system inclusion")
    return q, g, err, floor_g, lip, defect, nu


def certify(r, case, ids, outside, current):
    key = case["model"]+"_"+case["day"]+"_"+case["rounding"]+"_"+case["current"]
    c = [current[k] for k in ids]
    e = sum((current[k] for k in outside), Q(0))
    need(list(map(Q, case["current_weights"])) == c+[current[k] for k in outside],
         key+" current weights")
    face = case["face"]
    need(case["active_total"] and case["status"] == "PASS" and
         case["ids"] == ids and len(face) == len(case["x_bounds"]) == 16, key+" face")
    free = [j for j, t in enumerate(face) if t == "buy"]
    caps = [j for j, t in enumerate(face) if t in ("upper_buy", "upper_sell")]
    holds = [j for j, t in enumerate(face) if t == "hold"]
    zero = [j for j, t in enumerate(face) if t == "zero"]
    need(len(free+caps+holds+zero) == 16, key+" unknown face")
    z = {j: 1 if face[j].endswith("buy") else -1 for j in free+caps}
    need(set(case["margin"]) == {ids[j] for j in holds} and
         set(case["zero_slack"]) == {ids[j] for j in zero}, key+" margin support")
    if free:
        need(case["model"] == "H" and not case["dependent_total"] and
             all(t == 1 for t in z.values()), key+" H shape")
        coefficient = V
        constant = e+sum(c[j] for j in zero)-sum(c[j] for j in holds+caps+free)
    else:
        need(case["model"] == "B" and case["dependent_total"] and
             len(caps) == len(zero) == 8, key+" B shape")
        coefficient = U*sum(z.values())
        constant = e+sum(c[j] for j in zero)-sum(c[j]*z[j] for j in caps)
    cap = (1-FEE*constant)/(1+FEE*coefficient)
    turn = constant+coefficient*cap
    need(0 < cap <= 1 and turn >= e and cap == 1-FEE*turn, key+" capital")
    mid = [sum(interval(box))/2 for box in case["x_bounds"]]
    x = [mid[j] if j in free else c[j] if j in holds else U*cap if j in caps else Q(0)
         for j in range(16)]
    q, g, err, minimum, lip, defect, nu = inclusion(r, cap, free, x)
    if free:
        k = V-len(caps)*U
        h = FEE*(q+k*nu+U*sum(g[j] for j in caps))/(1+FEE*V)
        he = FEE*(err+k*RHO+U*len(caps)*err)/(1+FEE*V)
        lam, le = nu-h, RHO+he
    else:
        h = FEE*(q+U*sum(g[j] for j in caps))/(1+FEE*coefficient)
        he = FEE*err*(1+len(caps)*U)/(1+FEE*coefficient)
        left = max([Q(0)]+[g[j]+err+(h+he if c[j] else -h+he) for j in zero])
        right = min(g[j]-err-z[j]*h-he for j in caps)
        l0, l1 = interval(case["lambda_bounds"])
        need(left < l0 <= l1 < right, key+" dependent split")
        lam, le = (l0+l1)/2, (l1-l0)/2
    need(h > he and lam > le, key+" positive multipliers")
    need(check_bounds(case["h_bounds"], h-he, h+he, key+" h")[0] > 0 and
         check_bounds(case["lambda_bounds"], lam-le, lam+le, key+" lambda")[0] > 0, key)
    need(len(case["beta_bounds"]) == 16, key+" beta dimensions")
    intervals, margin = {}, {}
    for j, k in enumerate(ids):
        row = key+"/"+k
        rad = RHO if j in free else Q(0)
        l, u = x[j]-rad, x[j]+rad
        check_bounds(case["x_bounds"][j], l, u, row+" supplied target enclosure")
        need(l >= 0 and (u < U*cap if j not in caps else u == U*cap), row+" upper")
        intervals[k] = l, u
        if j in caps:
            beta = g[j]-lam-z[j]*h
            be = err+le+he
            b0, b1 = check_bounds(case["beta_bounds"][j], beta-be, beta+be, row+" beta")
            need(beta > be and b0 > 0, row+" positive cap multiplier")
        else:
            need(interval(case["beta_bounds"][j]) == (0, 0), row+" inactive cap")
        if j in z:
            need(l > c[j] if z[j] > 0 else 0 < l <= u < c[j], row+" side")
            if j in free:
                need(abs(g[j]-nu) <= err+RHO, row+" free moment")
        elif j in holds:
            need(c[j] == l == u > 0, row+" current hold")
            value = h-abs(g[j]-lam)
            slack_error = he+err+le
            need(value > slack_error and value-slack_error <= Q(case["margin"][k]) <= value+slack_error,
                 row+" strict hold")
            margin[k] = str(lower(value-slack_error))
        else:
            value = lam-g[j]+(-h if c[j] else h)
            slack_error = he+le+err
            need(value > slack_error and Q(case["zero_slack"][k]) > 0, row+" lower multiplier")
    intervals.update({k: (Q(0), Q(0)) for k in outside})
    need(abs(e+sum(abs(w-a) for w, a in zip(x, c))-turn) <= len(free)*RHO,
         key+" turnover")
    detail = dict(interiors=len(free), bordered_dimension=len(free)+1 if free else 0,
                  dependent=not bool(free), exit_weight=str(e), turnover=str(turn),
                  capital=str(cap), minimum_gross_lower=str(lower(minimum)),
                  lambda_lower=str(lower(lam-le)), h_lower=str(lower(h-he)),
                  contraction_upper=str(upper(lip)), shift_upper=str(upper(defect)),
                  hold_margin_lower=margin)
    return intervals, detail


def group(inputs, model, day):
    root = inputs/(model+"_"+day)
    detail = {}
    files = ("state.csv", "holdings.csv", "marks.csv", "forecast.json", "witness.json")
    need({p.name for p in root.iterdir()} == set(files), "isolated folder")
    state, = csv_rows(root/"state.csv")
    witness = json.loads((root/"witness.json").read_bytes())
    proof = witness["state"]
    need((state["model"], state["signal"]) == (model, day) == (proof["model"], proof["day"])
         and proof["forecast"] == MODELS[model]
         and proof["branch"] == ("historical_standard" if model == "H" else "boosted_standard"),
         "model or date")
    need(set(witness) == {"state", "cases", "forecast_sha256"} and
         witness["forecast_sha256"] == hashlib.sha256((root/"forecast.json").read_bytes()).hexdigest() and
         all(set(v) == {"held", "price"} for v in proof["positions"].values()), "witness inputs")
    nav, cash, pending, rights = [Q(state[k+"_usd"]) for k in ("nav", "settled", "unsettled", "rights")]
    need(nav > 0 and min(cash, pending, rights) >= 0 and
         (nav, cash, pending, rights) == tuple(Q(proof[k+"_usd"]) for k in
         ("nav", "available", "unsettled", "claims")), "money binding")
    if day == DATES[0]:
        need(nav == cash == 100000 and pending == rights == 0, "initial capital")
    marks = csv_rows(root/"marks.csv")
    prices = {r["security_id"]: Q(r["mark_usd"]) for r in marks}
    ids = proof["ids"]
    outside = proof["outside"]
    need(len(prices) == len(marks) and min(prices.values()) > 0 and
         all(r["signal"] == day and r["signal_at_utc"] == day+"T23:00:00+00:00" and
             r["active"] in ("0", "1") for r in marks), "signal prices")
    need(ids == [r["security_id"] for r in marks if int(r["active"])] and len(ids) == 16,
         "active selection")
    positions = csv_rows(root/"holdings.csv")
    n = {r["security_id"]: int(r["held_shares"]) for r in positions}
    need(len(positions) == len(n) == len(ids+outside) and
         set(n) == set(ids+outside) == set(proof["positions"]) and
         all(n[k] > 0 for k in outside), "position support")
    for p in positions:
        k = p["security_id"]
        need(p["model"] == model and p["signal"] == day and
             prices[k] == Q(p["mark_usd"]) == Q(proof["positions"][k]["price"]) and
             n[k] == proof["positions"][k]["held"] >= 0, k+" price or shares")
    exact = {k: prices[k]*qty/nav for k, qty in n.items()}
    need(nav == cash+pending+rights+nav*sum(exact.values()), "NAV sum")
    fc = json.loads((root/"forecast.json").read_bytes())
    need(proof["training_dates"] == fc["training_dates"] and
         proof["last_train_exit"] == fc["last_train_exit"] and
         proof["last_rank_exit"] == max(t[2] for t in fc["intervals"]), "training metadata")
    cases = {(c["rounding"], c["current"]): c for c in witness["cases"]}
    need(len(witness["cases"]) == 4 and set(cases) == set(MODES), "four combinations")
    points = {}
    records = {k: [] for k in n}
    for alg, rep in MODES:
        if alg not in points:
            points[alg] = scenarios(fc, MODELS[model], day, ids, alg)
        matrix, sha, rank = points[alg]
        c = cases[alg, rep]
        need(c["day"] == day and c["model"] == model and sha == c["sha256"],
             "matrix or model binding")
        now = exact if rep == "exact" else {k: binary(w) for k, w in exact.items()}
        boxes, record = certify(matrix, c, ids, outside, now)
        detail[alg+"/"+rep] = dict(record, sha256=sha, augmented_rank=rank)
        for k, (l, h) in boxes.items():
            a, b = l*nav/prices[k], h*nav/prices[k]
            need(a//1 == b//1, k+" crosses lot boundary")
            records[k].append((k in c["margin"], a//1))
    output, grouped = {}, {}
    for k, checks in sorted(records.items()):
        held, floors = zip(*checks)
        if all(held):
            need(n[k] == floors[0] == floors[2] > 0, k+" exact hold")
            result = "HOLD", n[k]
        else:
            need(not any(held) and len(set(floors)) == 1, k+" incompatible modes")
            result = "CELL", floors[0]
        output[model, day, k] = result
        grouped[k] = dict(status=result[0], target=result[1], mechanical=floors)
    return dict(cases=detail, targets=grouped), output


def compare(actual, expected):
    got = {}
    for r in actual:
        key = r["model"], r["signal"], r["security_id"]
        need(key not in got, "duplicate output")
        got[key] = r["rule_status"], int(r["target_shares"])
    need(got == expected, "different output")


def negative(inputs):
    root = inputs/"H_2020-01-31"
    proof = json.loads((root/"witness.json").read_bytes())
    state = proof["state"]
    ids, outside = state["ids"], state["outside"]
    c = next(x for x in proof["cases"] if (x["rounding"], x["current"]) == ("separate", "exact"))
    fc = json.loads((root/"forecast.json").read_bytes())
    r, digest, _ = scenarios(fc, "history", state["day"], ids, "separate")
    now = {k: v["held"]*Q(v["price"])/Q(state["nav_usd"]) for k, v in state["positions"].items()}
    need(digest == c["sha256"], "negative baseline")
    failures = {}

    def reject(name, point, current, expected):
        try:
            certify(r, point, ids, outside, current)
        except ValueError as exc:
            need(str(exc).endswith(expected), (name, str(exc)))
            failures[name] = str(exc)
            return
        raise ValueError("missed mutation "+name)

    altered = deepcopy(c)
    altered["lambda_bounds"] = ["-1", "-1"]
    reject("negative multiplier", altered, now, "lambda")
    altered = deepcopy(c)
    del altered["margin"][next(iter(altered["margin"]))]
    reject("missing hold", altered, now, "margin support")
    altered = deepcopy(c)
    j = c["face"].index("buy")
    altered["x_bounds"][j] = ["1/1000", "1/1000"]
    reject("wrong free center", altered, now, "bordered system inclusion")
    changed = dict(now)
    changed[outside[0]] = 0
    reject("missing exit same length", c, changed, "current weights")
    pair = next((i, j) for i in range(60) for j in range(i) if r[i] != r[j])
    i, j = pair
    fc["ranks"][i], fc["ranks"][j] = fc["ranks"][j], fc["ranks"][i]
    changed_digest = scenarios(fc, "history", state["day"], ids, "separate")[1]
    need(changed_digest != digest, "permuted matrix digest")
    failures["permuted ranks"] = dict(indices=pair, before=digest, after=changed_digest)
    return failures


def main(inputs, outputs):
    # Finish all proof checks before touching a single output.
    cases = {}
    totals = {}
    for day in DATES:
        for model in MODELS:
            cases[model+"_"+day], rows = group(inputs, model, day)
            totals[model+"_"+day] = rows
    complete = [s for rows in totals.values() for s, _ in rows.values()]
    need((len(complete), complete.count("HOLD"), complete.count("CELL")) == (70, 4, 66), "scope")
    negative_tests = negative(inputs)
    for key, rows in totals.items():
        compare(csv_rows(outputs/key/"targets.csv"), rows)
    print(json.dumps(dict(status="PASS", keys=70, holds=4, cells=66, rho=str(RHO), systems=16,
                          proof=cases, rejected=negative_tests), ensure_ascii=True, indent=2, sort_keys=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
