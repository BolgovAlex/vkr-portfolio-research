"""Independent S09-M5 lower audit. Use stdlib only. Run at repository root."""
import csv
import hashlib
import json
import struct
from collections import Counter
from fractions import Fraction as F
from pathlib import Path

M4, M5 = Path("S09_M4"), Path("S09_M5")
FEE, V, U = F(3, 10000), F(4, 5), F(1, 10)
GRID = 10**54
N = 60
J = range(16)
M4_HASH = "a8841e172e7992d4eff90be4469628b7112e5ea9cd93c94c3c077e9400f849ab"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def positive_det(matrix, skip=None):
    """Bareiss on principal submatrices. Each checked pivot is a leading minor."""
    rows = [[v for j, v in enumerate(row) if j != skip]
            for i, row in enumerate(matrix) if i != skip]
    prev = 1
    for i, row in enumerate(rows):
        pivot = row[i]
        check(pivot > 0, "positive leading minor")
        for r in rows[i + 1:]:
            for j in range(i + 1, len(row)):
                r[j], rest = divmod(pivot*r[j] - r[i]*row[j], prev)
                check(not rest, "inexact elimination")
        prev = pivot
    return prev


def matrix_check(matrix, sha):
    check(len(matrix) == N and all(len(row) == 16 for row in matrix), "shape")
    packed = b"".join(struct.pack("<16d", *r) for r in matrix)
    check(hashlib.sha256(packed).hexdigest() == sha, "matrix bytes")
    r = [list(map(F, row)) for row in matrix]
    scale = max(x.denominator for row in r for x in row)
    cols = [[x.numerator * (scale // x.denominator) for x in col] for col in zip(*r)]
    sums = list(map(sum, cols))
    gram = [[N*sum(x*y for x, y in zip(cols[i], cols[j])) - sums[i]*sums[j]
             for j in J] for i in J]
    det = positive_det(gram)
    # Reciprocal of the i-th diagonal of covariance^-1, by the cofactor identity.
    schur = [F(det, positive_det(gram, i)*(N*scale)**2) for i in J]
    return r, schur, 1 + V*max(0, max(map(max, r))), V*min(0, min(map(min, r)))


def pair(bounds):
    lo, hi = map(F, bounds)
    check(lo <= hi, "inverted box")
    return lo, hi


def overlaps(a, b):
    return a[0] <= b[1] and a[1] >= b[0]


def true_current(state, case):
    positions, ids = state["positions"], state["ids"] + state["outside"]
    check(len(set(ids)) == len(ids) == len(positions) and set(ids) == set(positions), "composition")
    nav = F(state["nav_usd"])
    check(nav > 0 and all(F(p["price"]) > 0 and p["held"] >= 0 for p in positions.values()), "units")
    initial = [F(positions[k]["price"])*positions[k]["held"]/nav for k in ids]
    if case["current"] == "binary64":
        initial = [F(float(x)) for x in initial]
    check(list(map(F, case["current_weights"])) == initial and sum(initial) <= 1, "current vector")
    check(abs(F(case["exit_weight"])-sum(initial[16:])) <= F(1, 10**44), "outside cost")
    return initial


def verify_root(c, r, case, gmin, gmax, diagnostic=None):
    # The existence proof is inherited from M4. Recheck the signs using interval
    # moments over the saved enclosure, without taking gradients from the solver.
    box = list(map(pair, case["x_bounds"]))
    A = pair(case["after_fee"])
    signs = case["face"]
    moving = [i for i in J if signs[i].endswith(("buy", "sell"))]
    cap = [i for i in J if "upper_" in signs[i]]
    free = [i for i in moving if i not in cap]
    dep = (len(cap) == 8 and signs.count("zero") == 8)
    check(dep == case["dependent_total"] and (not dep or case["active_total"]), "dependent cap")
    z = {i: 1 if signs[i].endswith("buy") else -1 for i in moving}
    sums = [sum(w[k] for w in box) for k in (0, 1)]
    check(overlaps(sums, [a*V for a in A]) if case["active_total"] else sums[1] < V*A[0], "total")
    tmin = tmax = sum(c[16:])
    for i, (l, h) in enumerate(box):
        check(l >= 0 and (overlaps((l, h), [a*U for a in A]) if i in cap else h < U*A[0]), "name")
        if i in moving:
            check(l > 0 and (l > c[i] if z[i] > 0 else h < c[i]), "sign")
        elif signs[i] == "hold":
            check(0 < l <= c[i] <= h, "kink")
        else:
            check(signs[i] == "zero" and h == 0, "zero position")
        tmin += max(0, c[i]-h, l-c[i])
        tmax += max(abs(c[i]-h), abs(l-c[i]))
    check(overlaps((tmin, tmax), pair(case["turnover"])) and
          overlaps((1-FEE*tmax, 1-FEE*tmin), A), "turnover incl exits")
    # Directed intervals for all 17 moments, including q, rounded on each scenario.
    scale = 10**58
    lows, highs = [0]*17, [0]*17
    k = (V-len(cap)*U) if case["active_total"] else 0
    check(not k or free, "missing interior mover")
    j = next((p for p in case['pivot_indices'] if p in free), free[0] if k else 0)
    gross = []
    for row in r:
        left, right = A
        for a, (l, h) in zip(row, box):
            left += a*(l if a >= 0 else h)
            right += a*(h if a >= 0 else l)
        check(gmin <= left <= right <= gmax and gmin > 0, "positive gross")
        if not diagnostic and k:
            # Remove the pivot using the exact total and issuer equalities.
            a = 1+U*sum(row[i] for i in cap)+k*row[j]
            const = sum((row[i]-row[j])*c[i] for i in J if signs[i] == 'hold')
            x0, x1 = sorted((a*A[0]+const, a*A[1]+const))
            for i in free:
                x0 += min((row[i]-row[j])*v for v in box[i])
                x1 += max((row[i]-row[j])*v for v in box[i])
            left, right = max(x0, left), min(x1, right)
            check(left <= right, "affine gross")
        gross.append((left, right))
        for i, coeff in enumerate(row+[F(1)]):
            lows[i] += (coeff*scale)//(right if coeff >= 0 else left)
            highs[i] -= (-coeff*scale)//(left if coeff >= 0 else right)
    lo, hi = [[F(value, N*scale) for value in a] for a in (lows, highs)]
    saved = case["gradient_bounds"]+[case["q_bounds"]]
    check(all(overlaps(pair(b), (l, h)) for b, l, h in zip(saved, lo, hi)), "moments")
    # Eliminate upper multipliers. If the total binds independently, obtain
    # lambda from one moving name not at the ceiling, with beta = 0.
    denominator = 1 + FEE*(U*sum(z[i] for i in cap) + (k*z[j] if k else 0))
    h0, h1 = [FEE*(g[-1]+U*sum(g[i] for i in cap)+k*g[j])/denominator for g in (lo, hi)]
    check(0 < h0 <= h1 and overlaps((h0, h1), pair(case["h_bounds"])), "fee tangent")
    if k:
        l0, l1 = lo[j]-max(z[j]*h0, z[j]*h1), hi[j]-min(z[j]*h0, z[j]*h1)
    elif dep:
        l0 = l1 = sum(pair(case["dual_window"]))/2
    else:
        l0 = l1 = F(0)
    check(l0 >= 0 and (not case["active_total"] or l0 > 0), "total multiplier")
    if not dep:
        check(overlaps((l0, l1), pair(case["lambda_bounds"])), "lambda mismatch")
    for i, tag in enumerate(signs):
        left, right = lo[i]-l1, hi[i]-l0
        if tag == "hold":
            if k and diagnostic != "separate":
                # The same G in both marginal gains matters. Bound their difference directly.
                d0 = d1 = 0
                for row, (lower, upper) in zip(r, gross):
                    x = (row[i]-row[j])*scale
                    d0 += x//(upper if x >= 0 else lower)
                    d1 -= (-x)//(lower if x >= 0 else upper)
                slack = min((1-z[j])*h0-F(d1, N*scale), (1+z[j])*h0+F(d0, N*scale))
            else:
                slack = h0-max(abs(left), abs(right))
            check(slack >= F(case["margin"][case["ids"][i]]) > 0, "hold margin "+case["ids"][i])
        elif tag == "zero":
            check(right < (-h1 if c[i] else h0), "wrong lower multiplier")
        else:
            a, b = sorted((z[i]*h0, z[i]*h1))
            if i in cap:
                check(left > b, "negative upper multiplier")
            else:
                check(overlaps((left, right), (a, b)), "stationarity")
    return box


def reaches_up(c, i, b):
    # For A>=10b and y_i=b use two necessary caps on A, from the sum and
    # a subset S of names. At A=10b both inequalities are sufficient.
    others = [c[j] for j in J if j != i]
    subset = [v for v in others if v > b]
    a0 = 1-FEE*(abs(c[i]-b)+sum(c[16:]))
    from_sum = (a0-FEE*(sum(others)+b))/(1-V*FEE)
    from_subset = (a0-FEE*sum(subset))/(1-len(subset)*U*FEE)
    return 10*b <= min(from_sum, from_subset)


def expected(lot, case, i, step, box, c, schur, gmax):
    cls = lot["classification"]
    hold = cls == "HOLD"
    m = int(lot["quantity"])
    l, h = box[i]
    if hold:
        check(m == int(lot["held"]) > 0 and abs(c[i]-m*step) < step, "cash threshold")
    else:
        check(m == l//step == h//step and l > m*step, "certified cell")
    for side in (["up" if c[i] < m*step else "down"] if hold else ["down", "up"]):
        up = side == "up"
        b = step*(m+int(up and not hold))
        delta = abs(c[i]-b) if hold else (b-h if up else l-b)
        margin = F(case["margin"][lot["security_id"]]) if hold else 0
        key = (lot["model"], lot["signal"], lot["security_id"], case["rounding"], case["current"], side)
        ok = reaches_up(c, i, b) if up else b > 0
        bound = delta**2*schur[i]/(2*gmax*gmax)+margin*delta
        lower = F((bound*GRID)//1, GRID) if ok else None
        check(not ok or (lower > 0 if delta else lower == 0 and hold), "lower rounding")
        status = "IMPOSSIBLE" if not ok else ("BOUNDED" if delta else "ZERO")
        attained = "NA" if not ok else ("YES" if up else "NO")
        others = [c[j] for j in J if j != i]
        cost = sum(c[16:])+abs(c[i]-b)+sum(others)-min(7*b, sum(min(v, b) for v in others))
        item = dict(ticker=lot["ticker"], classification=cls, quantity=F(m), threshold=b,
                    price=F(lot["price"]), nav=F(lot["price"])/step, face=lot["face"],
                    turnover_at_10b=F(cost), feasibility_slack=1-FEE*cost-10*b,
                    distance=delta, status=status, attained=attained, lower=lower)
        if hold:
            item.update(margin=margin, signed_offset=c[i]-b, mechanical=F(c[i]//step),
                        cash_status="ALREADY" if up else status, cash_lower=F(0) if up else lower,
                        cash_attained="YES" if up else attained)
        yield key, item


def build():
    index = M4/"outputs.json"
    check(digest(index) == M4_HASH, "M4 pin")
    pins = json.loads(index.read_bytes())
    check(digest(M4/"lots.csv") == pins["lots.csv"], "lots pin")
    lots = {(p["model"], p["signal"], p["security_id"]): p for p in read_csv(M4/"lots.csv")}
    check(len(lots) == 440, "lot coverage")
    paths = sorted(path for path in pins if path.startswith("certificates/"))
    check(len(paths) == 24, "state coverage")
    stats = Counter()
    rows = {}
    floors = []
    samples = {}
    systems = {}
    for path in paths:
        check(digest(M4/path) == pins[path], "certificate pin")
        data = json.loads((M4/path).read_bytes())
        state = data["state"]
        ids = state["ids"]
        check(len(ids) == 16 and len(data["cases"]) == 4 and
              {(c["current"], c["rounding"]) for c in data["cases"]} ==
              {(a, b) for a in ("exact", "binary64") for b in ("once", "separate")}, "variants")
        matrix = {}
        for case in data["cases"]:
            rounding = case["rounding"]
            check(case["status"] == "PASS" and
                  all(state[f] == case[f] for f in ("model", "day", "ids")), "case")
            if rounding not in matrix:
                matrix[rounding] = (case["sha256"], matrix_check(data["matrices"][rounding], case["sha256"]))
                stats["gram_matrices"] += 1
            sha, (r, schur, gmax, move) = matrix[rounding]
            check(sha == case["sha256"], "case matrix mismatch")
            c = true_current(state, case)
            gmin = 1-FEE*(sum(c)+V)+move
            floors.append(gmin)
            box = verify_root(c, r, case, gmin, gmax)
            systems[state["model"], state["day"], rounding, case["current"]] = dict(
                matrix=sha, exits=F(sum(c[16:])), dependent=str(case["dependent_total"]), dimension=F(16),
                g_floor=gmin, g_ceiling=gmax,
                **{f"inv_{i}": F(-(-GRID//v), GRID) for i, v in enumerate(schur)})
            if state["model"] == "H" and state["day"] in ("2020-01-31", "2020-02-28"):
                samples.setdefault(state["day"], (c, r, case, gmin, gmax))
            if state["outside"]:
                samples.setdefault("exit", (state, case))
            if case["dependent_total"]:
                samples.setdefault("dep", (c, r, case, gmin, gmax))
            if case["margin"]:
                samples.setdefault("hold", (c, r, case, gmin, gmax))
            stats["states_x_modes"] += 1
            stats["dependent"] += int(case["dependent_total"])
            stats["with_exit"] += int(bool(state["outside"]))
            for i, security in enumerate(ids):
                lot = lots[state["model"], state["day"], security]
                pos = state["positions"][security]
                face = case["face"][i]
                check(lot["ticker"] == state["tickers"][i] and lot["face"] == face and
                      F(lot["price"]) == F(pos["price"]) and int(lot["held"]) == pos["held"], "lot")
                if face == "zero":
                    continue
                check(lot["classification"] == face.split("_")[-1].upper(), "classification")
                step = F(pos["price"])/F(state["nav_usd"])
                for key, row in expected(lot, case, i, step, box, c, schur, gmax):
                    check(key not in rows, "duplicate expectation")
                    rows[key] = row
    check(Counter(x["classification"] for x in rows.values()) ==
          {"BUY": 1480, "SELL": 128, "HOLD": 176}, "queue")
    return rows, stats, min(floors), samples, systems


def compare(row, ref):
    for k, wanted in ref.items():
        v = row[k]
        if isinstance(wanted, F):
            v = F(v)
        check(v == ("" if wanted is None else wanted), f"{row.get('row_id', 'system')} {k}")
    if "lower" in ref:
        status = ref["status"]
        if status == "IMPOSSIBLE":
            check(row["upper"] == "", "no upper on empty side")
        else:
            check(F(row["upper"]) >= ref["lower"], "upper below lower")
            if status == "ZERO":
                check(F(row["upper"]) == 0, "positive upper at equality")
        if "cash_status" in ref:
            check(F(row["cash_upper"]) == (0 if ref["cash_status"] == "ALREADY" else F(row["upper"])),
                  "cash upper")


def audit_summary(block, ref):
    check(len(ref) == block["rows"] and Counter(x["status"] for x in ref.values()) == block["status"],
          "summary counts")
    positive = {k: v["lower"] for k, v in ref.items() if v["status"] == "BOUNDED"}
    best = min(positive.values())
    keys = sorted(k for k, v in positive.items() if v == best)
    check(F(block["minimum_lower"]) == best and sorted(block["argmin_lower"]) == keys,
          "minimum or argmin")
    return {"minimum_positive": str(best), "rows": keys}


def negative(rows, refs, samples, summary):
    tests = {}

    def reject(label, f, *args):
        try:
            f(*args)
        except ValueError as exc:
            tests[label] = str(exc)
            return
        raise ValueError(f"undetected mutation {label}")

    state, case = samples["exit"]
    reject("drop_exit", true_current, state, dict(case, current_weights=case["current_weights"][:16]))
    reject("zero_exit_cost", true_current, state, dict(case, exit_weight="0"))
    c, r, case, gmin, gmax = samples["dep"]
    reject("replace_target_vector", verify_root, c, r, dict(case, x_bounds=[("0", "0")]*16), gmin, gmax)
    reject("ignore_dependency", verify_root, c, r, dict(case, dependent_total=False), gmin, gmax)
    reject("nonpositive_capital", verify_root, c, r, case, 0, gmax)
    reject("rank_loss", positive_det, [[1, 1], [1, 1]])
    c, r, case, gmin, gmax = samples["hold"]
    reject("inflated_kink", verify_root, c, r, dict(case, margin=dict.fromkeys(case["margin"], "1")), gmin, gmax)
    reject("wrong_aggregate_min", audit_summary, dict(summary["trades"], minimum_lower="0"),
           {k: v for k, v in refs.items() if v["classification"] != "HOLD"})

    def mutate(label, key, **kwargs):
        reject(label, compare, dict(rows[key], **kwargs), refs[key])

    arg, = summary["trades"]["argmin_lower"]
    least = refs[arg]["lower"]
    mutate("inflated_minimum", arg, lower=str(least+F(1, GRID)))
    mutate("divisor_59", arg, lower=str(least*N/59))
    mutate("strict_down", arg, attained="YES")
    mutate("different_objective", arg, distance="0")
    equal = next(k for k, v in refs.items() if v["status"] == "ZERO")
    mutate("equality_counts_as_sale", equal, cash_attained="YES")
    below = next(k for k, v in refs.items() if v.get("cash_status") == "ALREADY")
    mutate("confuse_reverse_with_cash", below, cash_lower=rows[below]["lower"])
    mutate("closed_up", below, attained="NO")
    empty = next(k for k, v in refs.items() if v["status"] == "IMPOSSIBLE")
    mutate("empty_as_zero", empty, lower="0")

    # Reproduce the two preliminary failures without changing the saved input.
    attempts = []
    for day, mode in (("2020-01-31", "separate"), ("2020-02-28", "paired")):
        args = samples[day]
        try:
            verify_root(*args, mode)
        except ValueError as exc:
            check(str(exc).startswith("hold margin "), "unexpected diagnostic")
            attempts.append(dict(signal=day, model="H", rounding=args[2]["rounding"], current=args[2]["current"],
                                 probe=mode, status="STOP", reason=str(exc), affine_recheck="PASS"))
        else:
            raise ValueError("unreproduced preliminary result")
        verify_root(*args)
    return tests, attempts


def main():
    expectations, stats, floor, samples, systems = build()
    for entry in read_csv(M5/"systems.csv"):
        key = tuple(entry[field] for field in ("model", "signal", "rounding", "current"))
        compare(entry, systems.pop(key))
    check(not systems, "missing system")
    records, refs = {}, {}
    for kind in ("trades", "holds"):
        for row in read_csv(M5/(kind+".csv")):
            key = tuple(row[field] for field in ("model", "signal", "security_id", "rounding", "current", "side"))
            name = row["row_id"]
            check(name and name not in records and (row["classification"] == "HOLD") == (kind == "holds"),
                  "row id or wrong queue")
            records[name], refs[name] = row, expectations.pop(key)
            compare(row, refs[name])
    check(not expectations, "incomplete rows")
    summary = json.loads((M5/"summary.json").read_bytes())
    minima = {}
    for kind, hold in (("trades", False), ("holds", True)):
        use = {k: v for k, v in refs.items() if (v["classification"] == "HOLD") == hold}
        minima[kind] = audit_summary(summary[kind], use)
        if hold:
            check(Counter(a["cash_status"] for a in use.values()) == summary["hold_cash"], "lower threshold")
        else:
            for field, part in (("side", "by_side"), ("model", "by_model"), ("classification", "by_class")):
                groups = {records[key][field] for key in use}
                check(groups == set(summary[part]), "summary support")
                for group in groups:
                    subset = {k: v for k, v in use.items() if records[k][field] == group}
                    minima[group] = audit_summary(summary[part][group], subset)
    tests, attempts = negative(records, refs, samples, summary)
    print(json.dumps(dict(status="PASS", stats=stats, gross_floor=str(floor),
                          rows_checked=len(refs), minima=minima, cash=summary["hold_cash"],
                          rejected=tests, preliminary=attempts,
                          verified_files={p: digest(M5/p) for p in
                                          ("systems.csv", "trades.csv", "holds.csv", "summary.json")}),
                     ensure_ascii=True, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
