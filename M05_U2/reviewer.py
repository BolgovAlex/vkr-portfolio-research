"""M05-U2 independent audit. Read pinned aggregates and certificates only."""
import csv
import gzip
import io
import json
import subprocess
from fractions import Fraction as Q
from hashlib import sha1, sha256
from itertools import combinations, product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PINS = {
    "inputs.json": "e895f502c2bbcd84e95dd99c0a43b3eca785fc134e145ac435b542e107f40abc",
    "PROTOCOL.md": "21387fc8b1f516eb2c4f91ca78bd4ec2db29edfb18f63d34ee7c611be65838ca",
}
EXTERNAL = {
    "probe_m05.py": "hq", "HQ_REVIEW_R9.md": "r9",
    "rights_control.py": "hq10", "HQ_REVIEW_R10.md": "r10",
}
CAPS = "research/algorithm_growth/annual_joint_caps/"
FEE = Q(3, 10000)
SHOCKED = Q(4, 5) * Q(99, 100)


def verified_inputs():
    header = {name: (HERE / name).read_bytes() for name in PINS}
    for name, pin in PINS.items():
        assert sha256(header[name]).hexdigest() == pin, name
    files = {}
    for rec in json.loads(header["inputs.json"]):
        path, rev = rec["path"], rec["revision"]
        local = ROOT / path
        if path.startswith("research/hq_reviews/"):
            # The HQ files belong to other commits. A standalone export
            # places their pinned bytes next to the repository.
            side = ROOT.parent / EXTERNAL[local.name] / local.name
            if side.is_file():
                raw = side.read_bytes()
            else:
                raw = subprocess.check_output(["git", "show", f"{rev}:{path}"], cwd=ROOT)
        else:
            raw = local.read_bytes()
        assert sha256(raw).hexdigest() == rec["sha256"], (rev, path)
        assert sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == rec["blob"], path
        assert path not in files
        files[path] = raw
    assert len(files) == 25
    return files


def dot(u, v):
    return sum((a * b for a, b in zip(u, v, strict=True)), Q(0))


def det(square):
    if not square:
        return Q(1)
    return sum((-1)**i * a * det([row[:i] + row[i+1:] for row in square[1:]])
               for i, a in enumerate(square[0]))


def solve(square, target):
    # Cramer's rule, order at most three. Empty basis is intentional.
    d = det(square)
    for i in range(len(square)):
        yield det([row[:i] + [v] + row[i+1:]
                   for row, v in zip(square, target, strict=True)]) / d


def expand(indices, values, n):
    answer = [Q(0)] * n
    for j, v in zip(indices, values, strict=True):
        answer[j] = v
    return tuple(answer)


def minors(cols):
    """All maximal nonsingular minors, including choices of independent rows."""
    for k in range(min(3, len(cols)), -1, -1):
        found = False
        for rows in combinations(range(3), k):
            for idx in combinations(range(len(cols)), k):
                square = [[cols[j][i] for j in idx] for i in rows]
                if det(square):
                    found = True
                    yield rows, idx, square
        if found:
            return


def independent(cols, rhs, cost):
    primals, duals = set(), set()
    for rows, idx, square in minors(cols):
        x = expand(idx, solve(square, [rhs[i] for i in rows]), len(cols))
        if all(v >= 0 for v in x) and all(
                dot(x, [c[i] for c in cols]) == d for i, d in enumerate(rhs)):
            primals.add(x)
        # Solve the transposed active constraints even when the corresponding
        # primal basis fails. Other row multipliers are set to zero.
        transpose = list(map(list, zip(*square)))
        y = expand(rows, solve(transpose, [cost[j] for j in idx]), 3)
        if all(dot(c, y) >= r for c, r in zip(cols, cost, strict=True)):
            duals.add(y)
    return len(rows), primals, duals


def separator(cols, rhs):
    # Normalize a separating hyperplane by y.rhs = -1.
    for rows, idx, square in minors(cols + [rhs]):
        if len(cols) in idx:
            transpose = list(map(list, zip(*square)))
            y = expand(rows, solve(transpose, [0] * (len(rows)-1) + [-1]), 3)
            if all(dot(c, y) >= 0 for c in cols):
                assert dot(rhs, y) == -1
                return y
    raise AssertionError("no independent infeasibility witness")


def vector(seq):
    assert all(type(v) in (str, int) for v in seq)
    return tuple(map(Q, seq))


def show(vec):
    return "(" + ",".join(map(str, vec)) + ")"


def check_lp(case):
    name = case["name"]
    lots = list(map(vector, case["columns"]))
    assert all(min(lot) >= 0 and lot[4] <= lot[3] for lot in lots), name
    cols = [(b+s, s+a/2, e) for b, s, e, a, r in lots]
    cost = [r for b, s, e, a, r in lots]
    rhs = vector(case["rhs"])
    V, s0, E = rhs
    p, h = vector(case["rho"])
    assert min(p, h) >= 0
    invalid = [i for i, (b, s, e, a, r) in enumerate(lots) if r > p*s + h*e]
    rank, X, Y = independent(cols, rhs, cost)
    assert case["rank"] == rank and Y, name
    if not X:
        assert case["status"] == "INFEASIBLE", name
        f = vector(case["farkas"])
        assert dot(rhs, f) < 0 and all(dot(c, f) >= 0 for c in cols), name
        print(name, "rank", rank, "INFEASIBLE", show(separator(cols, rhs)))
        return
    assert case["status"] == "OPTIMAL", name
    value, x = max((dot(z, cost), z) for z in X)
    bound, y = min((dot(z, rhs), z) for z in Y)
    assert Q(case["opt"]) == value == bound <= 2*s0, name
    assert sum(t > 0 for t in x) <= rank
    # The submitted witnesses need not match our basis, or even be basic.
    u, w = vector(case["x"]), vector(case["y"])
    assert all(t >= 0 for t in u) and dot(u, cost) == dot(w, rhs) == value, name
    slacks = tuple(dot(w, c) - r for c, r in zip(cols, cost, strict=True))
    assert slacks == vector(case["dual_slack"]) and all(d >= 0 for d in slacks), name
    assert all(v*d == 0 for v, d in zip(u, slacks, strict=True))
    for z in (x, u):
        B, S, H, A, R = (dot(z, [lot[i] for lot in lots]) for i in range(5))
        assert (B+S, S+A/2, H) == rhs and value == R <= A, name
        L = B - S + FEE*V - H - A
        assert 2*s0 == V - H - L + FEE*V
    assert invalid == case["invalid_rho_columns"], name
    if not invalid:
        candidate = (0, 2*p/(2+p), 2*h/(2+p))
        assert all(dot(c, candidate) >= r for c, r in zip(cols, cost, strict=True))
        coarse = dot(rhs, candidate)
        assert Q(case["coarse"]) == coarse >= value, name
    else:
        coarse = None
        assert case["coarse"] is None, name
    if name == "strict":
        assert value == 8 < coarse == Q(608, 51)
    if name == "tight":
        assert value == coarse
    if name == "sold_ignored":
        assert coarse is None and any(s and not e and r > 0 for b, s, e, a, r in lots)
    if name == "unused_invalid":
        assert invalid and all(x[i] == 0 for i in invalid)
    if name == "cash":
        # Both lots must be purchased before any sale. Initial cash here is 150.
        assert len(cols) == 1 and x == (2,) and lots[0][0]*(1+FEE) <= 150 < B*(1+FEE)
    if name == "fractional":
        assert len(cols) == 1 and x == (Q(1, 2),)
    if name == "duplicate":
        assert rank == 1 and len(X) == 2 and (0, 0, 0) in cols
    if name == "zero":
        assert rank == value == 0
    if name == "degenerate":
        assert sum(t > 0 for t in x) < rank
    if name == "orphan":
        assert S == E == 0 < value and invalid
    if name == "no_claims":
        assert s0 == A == value == 0
    print(name, "rank", rank, "basic points", len(X), len(Y), "x", show(x), "y", show(y),
          "opt", value, "coarse", coarse)


def aggregates(files):
    plan = json.loads(files[CAPS + "protocol.json"])
    transfer = json.loads(files[CAPS + "transfer/protocol.json"])
    assert plan["initial_usd"] == 100000 and Q(plan["commission_bps"])/10000 == FEE
    assert plan["profiles"]["conservative"] == {"confidence": "99/100", "loss_limit_usd": 10000}
    assert plan["families"] == {"series": ["pair_12", "pair_34"],
                                 "separated": ["pair_13", "pair_24"]}
    runs = json.loads(gzip.decompress(files[CAPS + "transfer/paths.json.gz"]))
    assert set(runs) == set(transfer["calendars"])
    runs[plan["origin"]] = json.loads(gzip.decompress(files[CAPS + "paths.json.gz"]))
    previous = json.loads(files["M05_U1/result.json"])["rows"]
    table, hashes = {}, {}
    for day, reports in runs.items():
        assert [r["mode"] for r in reports] == [0, 1, 2]
        terminal = (plan if day == plan["origin"] else transfer["calendars"][day])["terminal"]
        for mode, method, mask in product(range(3), plan["methods"], plan["access"]):
            book = reports[mode]["results"][f"conservative/{method}/20"][mask]
            key = f"{day}/{mode}/{method}/{mask}"
            assert book["complete"] and book["marks"] == 253 and book["last_mark"] == terminal
            digest = book["trace_sha256"]
            n, e, c, loss = vector([book[f + "_usd"] for f in
                                    ("nav", "retained_equity", "fees", "loss")])
            assert n + loss == 100000 and min(n-e, e, c) >= 0
            assert hashes.setdefault(digest, (n, e, c, loss)) == (n, e, c, loss)
            # Residual NAV = initial - V + 2*S - C + A. Keep 2*S0 exact.
            turnover = c / FEE
            twice = n - e - 100000 + turnover + c
            after = n - e + SHOCKED*e
            t = after - 90000
            a, b = vector(previous[f"{method}/{day}/{mode}/{mask}"])
            assert (a, b) == (loss + e/5, 4*e/5) and t == 10000 - a - b/100
            cap = min(n-e, twice)
            assert 0 < t and t + Q(1, 100) <= cap and twice <= 2*turnover, key
            cents = (100*t).numerator // (100*t).denominator
            assert after - Q(cents, 100) >= after - t == 90000 > after - Q(cents+1, 100)
            # U - t has the sign of rho*(2*S0 + 2*E - t) - 2*t.
            slope = twice + 2*e - t
            assert slope > 0
            star = 2*t/slope
            row = dict(key=key, trace_sha256=digest, nav=n, E=e, L=loss, C=c, V=turnover,
                       S0=twice/2, cap=cap, t=t, rho_star=star, cents=cents, actual="UNKNOWN")
            for rho in (0, star/2, star, star + Q(1, 10**12)):
                gap = (rho*(twice+2*e)/(2+rho)) - t
                assert (gap > 0) == (rho > star) and (gap == 0) == (rho == star)
            for p in (3, 4, 5):
                amount = p*(twice+2*e)/(200+p)
                assert (amount > t) == (Q(p, 100) > star)
                # Set A=R=U and verify the binding aggregate rho inequality.
                assert amount == Q(p, 100) * (e + (twice-amount)/2)
                row[f"U{p}"] = amount
                row[f"if{p}"] = "UNKNOWN" if amount > t else "PASS"
            assert 0 <= row["U3"] <= row["U4"] <= row["U5"] <= cap
            # Aggregate feasibility only. All constraints are affine in R.
            for R in (0, t, t+Q(1, 100), cap):
                S = (twice-R)/2
                B = turnover-S
                cash = 100000-B+S-c
                assert min(S, B, cash) >= 0 and cash + e + R == n
                assert (100000 - cash - SHOCKED*e > 10000) == (R > t)
            table[key] = row
    assert len(table) == len(previous) == 90 and len(hashes) == 85
    assert min(r["t"] for r in table.values()) == Q("590.659979")
    return table, list(runs), plan


def check_csv(table, raw):
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    for row, expected in zip(rows, sorted(table.values(), key=lambda r: (r["rho_star"], r["key"])),
                             strict=True):
        assert row.keys() == expected.keys()
        for field, value in expected.items():
            saved = row[field] if isinstance(value, str) else Q(row[field])
            assert saved == value, (expected["key"], field, saved, value)
        assert int(row["cents"]) == expected["cents"]
    print("90 keys, 85 digests, all actual UNKNOWN. Minimum t", min(r["t"] for r in table.values()))


def interval(a, b):
    """Solve (1-q)*a + q*b <= 1/100 exactly on [0,1]."""
    eps = Q(1, 100)
    if max(a, b) <= eps:
        return (0, 1)
    if min(a, b) > eps:
        return None
    root = (eps-a)/(b-a)
    assert (1-root)*a + root*b == eps
    return (0, root) if a < b else (root, 1)


def laws(table, days, plan, proofs):
    covered = set()
    entries = proofs["gaps_by_q"]
    lookup = {(row["percent"], row["law"]): row for row in entries}
    assert len(entries) == len(lookup) == 36
    for p in (3, 4, 5):
        gaps = {key for key, row in table.items() if row[f"if{p}"] == "UNKNOWN"}
        count = len({table[key]["trace_sha256"] for key in gaps})
        assert count == {3: 1, 4: 3, 5: 5}[p]
        assert proofs["counts"][str(p)] == {"unknown_keys": len(gaps), "unknown_hashes": count}
        left, right = 0, 1
        for day, method, family in product(days, plan["methods"], plan["families"]):
            endpoints = []
            for q in (0, Q(1, 2), 1):
                weights = {}
                for mode, numerator in enumerate((1, 4, 4)):
                    for mask in ["base", *plan["families"][family]]:
                        prob = (1-q) if mask == "base" else Q(q, 2)
                        key = f"{day}/{mode}/{method}/{mask}"
                        weights[key] = prob * Q(numerator, 9)
                assert sum(weights.values()) == 1 and min(weights.values()) >= 0
                if q == Q(1, 2):
                    assert min(weights.values()) == Q(1, 36) > Q(1, 100)
                    covered.update(weights)
                endpoints.append(sum((weights[k] for k in gaps & weights.keys()), Q(0)))
            a, mid, b = endpoints
            assert a + b == 2*mid
            allowed = interval(a, b)
            row = lookup[p, f"{day}/{method}/{family}"]
            assert sorted(row["missing"]) == sorted(gaps & weights.keys())
            assert vector([row["p0"], row["p1"]]) == (a, b)
            assert vector(row["certified_q"]) == (allowed or ())
            lo, hi = allowed if allowed else (1, 0)
            left, right = max(lo, left), min(hi, right)
        joint = (left, right) if left <= right else None
        assert joint == ((0, Q(9, 50)) if p in (3, 4) else None)
        assert vector(proofs["common_certified_q"][str(p)]) == (joint or ())
        print(f"rho {p}%, gaps {len(gaps)} keys, {count} digests, q",
              f"[{left},{right}]" if joint else "empty")
    assert covered == table.keys()


def payment_timing(cases):
    assert len(cases) == 2 and cases[0]["sha256"] != cases[1]["sha256"]
    buy, sale, equity = Q(53137), Q("36527.27"), Q("8367.78")
    small = Q("0.0075")
    events = "start buy accrue sell settle pay terminal".split()
    for due, item in zip((5, 7), cases, strict=True):
        trace = item["trace"]
        encoded = json.dumps(trace, sort_keys=True, separators=(",", ":")).encode()
        assert sha256(encoded).hexdigest() == item["sha256"]
        assert [r["event"] for r in trace] == events
        assert trace[2]["due"] == due and trace[2]["amount"] == 600
        assert trace[2]["other_due"] == 5 and Q(trace[2]["other_amount"]) == small
        for i, row in enumerate(trace):
            B = buy if i >= 1 else 0
            S = sale if i >= 3 else 0
            A = 600 + small if i >= 2 else 0
            C = (B+S)*FEE
            paid = 600*(i >= due) + small*(i >= 5)
            R = A - paid
            pending = sale*(1-FEE) if i == 3 else 0
            cash = 100000 + S - B - C + paid - pending
            assert row["step"] == i and row["units"] == (0, 2, 2, 1, 1, 1, 1)[i]
            assert cash >= 0 and R >= 0
            assert vector([row[k] for k in "B S C A paid R cash unsettled".split()]) == (
                B, S, C, A, paid, R, cash, pending)
        nav = cash + pending + R + equity
        loss = 100000 - (cash + pending + equity*SHOCKED)
        assert nav == Q(trace[-1]["nav"]) == Q("92331.158219")
        assert equity == Q(trace[-1]["E"])
        assert 2*S + A == (B+S) - equity - (100000 - nav) + C
        assert loss == 100000 - nav + (1-SHOCKED)*equity + R
        assert (loss > 10000) == (due == 7)
        assert vector([item[k] for k in "B S C E A R V nav cash unsettled loss".split()]) == (
            B, S, C, equity, A, R, B+S, nav, cash, pending, loss)
        print("synthetic", item["sha256"], "R", R, "loss", loss)


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    files = verified_inputs()
    print("Protocol, manifest and 25 input SHA-256 and Git blob checks passed")
    proof_bytes = (HERE / "proofs.json").read_bytes()
    csv_bytes = (HERE / "classification.csv").read_bytes()
    print("proofs.json", sha256(proof_bytes).hexdigest())
    print("classification.csv", sha256(csv_bytes).hexdigest())
    proofs = json.loads(proof_bytes)
    cases = proofs["lp"]
    expected = ("strict tight degenerate duplicate zero orphan mixed incompatible cash "
                "fractional sold_ignored unused_invalid no_claims").split()
    assert sorted(c["name"] for c in cases) == sorted(expected)
    for case in cases:
        check_lp(case)
    table, days, plan = aggregates(files)
    check_csv(table, csv_bytes)
    laws(table, days, plan, proofs)
    payment_timing(proofs["synthetic"])
    print("Independent M05-U2 checks passed")


if __name__ == "__main__":
    main()
