"""M05-U4. Exact projection for a strict paired lower-quantile comparison."""
import argparse
import csv
from fractions import Fraction as F
from functools import lru_cache
import hashlib
import io
from itertools import combinations, pairwise, product
import json
import os
from pathlib import Path
import subprocess
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = "fa0528e64eb262e07bd3e87d66882642425f5762fed1ce53881041d734d36313"
PLAN = "68294b5ef458f28997905085e7edcf2a19819a94bcf4d7510a8e81e36c56b84b"
FOLDERS = {
    "f434111fe22c259a61ba0f2f3e01042a452af96c": "base",
    "d19fc5ac9bfb121df86186a9f8f06ae9e5bc984c": "src",
    "b00c3833f540b2b4871ebe9b89a6e3ee0a4a8af0": "src",
    "71870ae072f8fef4ba9203a6400d6c0b6693902b": "t1",
    "77dbd56d1c421006c0354d3fedf044d20d549757": "ctrl",
    "f0a92a1a4d801b5cc19794c49a94156f731ea353": "hq",
    "fe7918b9df374bbe62636bf80b83a93c59f53460": "src",
    "d15aa13789de712b615b144ec151d8fc67401ec6": "ctrl12",
    "bbfc72b8c42bb729b551f2a402bab7d10bea7a42": "hq12"
}
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
T1 = "71870ae072f8fef4ba9203a6400d6c0b6693902b"
U3 = "fe7918b9df374bbe62636bf80b83a93c59f53460"
HQ = "d15aa13789de712b615b144ec151d8fc67401ec6"
T = "research/algorithm_growth/m05_t1_r10/evidence/"
C = "research/algorithm_growth/annual_joint_caps/"
DAYS = ("2017-03-31", "2018-04-30", "2020-12-31")
FAMILIES = {"series": ["pair_12", "pair_34"], "separated": ["pair_13", "pair_24"]}
METHODS = ("kelly", "markowitz")
ZERO, ONE, EPS, TAIL = F(0), F(1), F(1, 100), F(1, 100)
D = F("2303.957476")


def check(ok, context):
    if not ok:
        raise ValueError(context)


def pinned():
    raw = (HERE / "inputs.json").read_bytes()
    check(hashlib.sha256(raw).hexdigest() == MANIFEST, "inputs.json")
    check(hashlib.sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest() == PLAN, "protocol")
    data = {}
    for item in json.loads(raw):
        rev, path = item["revision"], item["path"]
        directory = FOLDERS[rev]
        p = (ROOT if directory == "src" else ROOT.parent / directory) / path
        if not p.is_file():
            p = ROOT / path
        if p.is_file():
            buf = p.read_bytes()
        else:
            buf = subprocess.check_output(["git", "show", rev + ":" + path], cwd=ROOT,
                                          env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))
        check(hashlib.sha256(buf).hexdigest() == item["sha256"], path)
        check(hashlib.sha1(f"blob {len(buf)}\0".encode()+buf).hexdigest() == item["blob"], path)
        check((rev, path) not in data, "duplicate manifest entry")
        data[rev, path] = buf
    check(len(data) == 42, "input count")
    return data


class Atom(NamedTuple):
    key: str
    h: str
    a: F
    b: F

    def value(self, delta):
        return self.a + self.b * delta


def archive(data):
    plan = json.loads(data[BASE, C + "protocol.json"])
    check(plan["families"] == FAMILIES and plan["profiles"]["conservative"]["confidence"] == "99/100",
          "archived law")
    raw = data["d19fc5ac9bfb121df86186a9f8f06ae9e5bc984c", "M05_U2/classification.csv"]
    rows, seen = {}, {}
    for rec in csv.DictReader(io.StringIO(raw.decode())):
        key, h = rec["key"], rec["trace_sha256"]
        loss, e = F(rec["L"]), F(rec["E"])
        check(key not in rows and len(bytes.fromhex(h)) == 32, key)
        check(e >= 0 and F(rec["nav"]) + loss == 100000, key)
        check(seen.setdefault(h, (loss, e)) == (loss, e), h)
        rows[key] = Atom(key, h, loss + e/5, 4*e/5)
    keys = {f"{d}/{i}/{m}/{a}" for d, i, m, a in product(DAYS, range(3), METHODS, plan["access"])}
    check(len(rows) == 90 and keys == set(rows) and len(seen) == 85, "support")
    kh, mh = [{r.h for r in rows.values() if f"/{m}/" in r.key} for m in METHODS]
    check(not kh & mh and (len(kh), len(mh)) == (45, 40), "hash separation")
    t, rv = (json.loads(data[T1, T + name]) for name in ("results.json", "independent-review.json"))
    check(t["status"] == rv["status"] == "VERIFIED" and t["mode"] == 0 and t["equity_cap"] == 20, "T1")
    check(t["independent_review_sha256"] == hashlib.sha256(data[T1, T+"independent-review.json"]).hexdigest(),
          "T1 receipt")
    fixed = {}
    for rec in t["results"]:
        w = rv["books"][rec["book"]]
        r = rows[DAYS[1] + "/0/" + rec["book"].replace("-", "/")]
        check(rec["trace_sha256"] == w["trace_sha256"] == r.h, "T1 trace")
        check(rec["witness_sha256"] == w["witness_sha256"], "T1 witness")
        check(F(rec["dividend_receivables_usd"]) == F(w["rights"]) == 0, "T1 rights")
        check(F(rec["slack_usd"]) == 10000 - r.value(EPS) and rec["terminal"] == "2019-05-01", "T1 mark")
        fixed[r.h] = ZERO
    check(len(fixed) == 3 and len(mh - fixed.keys()) == 39, "T1 count")
    return rows, fixed


def law(rows, day, family, fixed):
    def group(m):
        atoms = []
        for j, mask in product(range(3), ["base", *FAMILIES[family]]):
            r = rows[f"{day}/{j}/{m}/{mask}"]
            atoms.append(r._replace(a=r.a + fixed.get(r.h, ZERO)))
        return atoms
    return group("kelly"), group("markowitz")


def masses(q):
    return tuple(F(n, 9) * s for n in (1, 4, 4) for s in (1-q, q/2, q/2))


def q_samples():
    def sums(mult):
        vals = {0}
        for n in mult:
            vals |= {x+n for x in vals}
        return vals - {0}
    nodes = sorted({ZERO, ONE} | {18*TAIL/n for n in sums((1, 4, 4)*2)}
                   | {1-9*TAIL/n for n in sums((1, 4, 4))})
    return sorted(set(nodes) | {(a+b)/2 for a, b in pairwise(nodes)})


@lru_cache(None)
def heavy(q):
    # All inclusion-minimal subsets with mass strictly above the tail budget.
    w = masses(q)
    support = [i for i, p in enumerate(w) if p]
    out = []
    for size in range(1, len(support)+1):
        for subset in combinations(support, size):
            if any(set(s).issubset(subset) for s in out):
                continue
            if sum(w[i] for i in subset) > TAIL:
                out.append(subset)
    return out


def k_segments(atoms, q):
    # K is fixed at known amounts and at zero for any free coordinates.
    weights = masses(q)
    allowed = [i for i, p in enumerate(weights) if p > 0]
    points = {-EPS, EPS}
    for i, j in combinations(allowed, 2):
        a, b = atoms[i], atoms[j]
        if a.b != b.b and -EPS < (d := (a.a-b.a)/(b.b-a.b)) < EPS:
            points.add(d)
    for left, right in pairwise(sorted(points)):
        mass = ZERO
        for i in sorted(allowed, key=lambda i: atoms[i].value((left+right)/2), reverse=True):
            mass += weights[i]
            if mass > TAIL:
                yield left, right, atoms[i]
                break


def restrict(left, right, demands, caps):
    # Intersect a+b*delta <= cap_h, including equality, for all required atoms.
    for h, a, b in demands:
        bound = caps.get(h, ZERO)
        if b > 0:
            right = min(right, (bound-a)/b)
        elif b < 0:
            left = max(left, (bound-a)/b)
        elif a > bound:
            return None
        if left > right:
            return None
    return left, right


def project(left, right, demands, free):
    """Project one heavy-set violation. Free hashes have closed upper domain [0,D].
    A fixed amount has already been added to the intercept of the corresponding atom.
    Return None, an orthant with its least point, or a full system of mixed inequalities.
    """
    cap = {h: D for h, _, _ in demands if h in free}
    interval = restrict(left, right, demands, cap)
    if interval is None:
        return None
    lo, hi = interval
    variable = [(h, a, b) for h, a, b in demands if h in free]
    floor = {}
    for h, a, b in variable:
        value = min(a+b*lo, a+b*hi)
        if value > floor.get(h, ZERO):
            floor[h] = value
    feasible = restrict(lo, hi, demands, floor)
    if feasible is not None:
        return floor, feasible[0], []
    # Fourier-Motzkin elimination: every variable lower endpoint must be
    # no greater than every variable upper endpoint. Keep non-axis facets.
    extra = []
    for h, a, b in variable:
        for j, c, e in variable:
            if b > 0 and e < 0:
                coeff = {h: -e}
                coeff[j] = coeff.get(j, ZERO) + b
                rhs = -e*a + b*c
                if sum(t*floor.get(k, ZERO) for k, t in coeff.items()) < rhs:
                    extra.append(dict(coeff=coeff, rhs=rhs))
    check(extra, "missing projection facet")
    return floor, None, extra


def quantile(values, weights):
    cumulative = ZERO
    for v, w in sorted(zip(values, weights)):
        cumulative += w
        if cumulative >= 1-TAIL:
            return v
    raise ValueError("invalid mass")


def witness(rows, fixed, day, family, q, delta, rights):
    k, m = law(rows, day, family, fixed)
    w = masses(q)
    kv = [r.value(delta) for r in k]
    mv = [r.value(delta) + rights.get(r.h, ZERO) for r in m]
    a, b = quantile(kv, w), quantile(mv, w)
    ge = sum((p for p, z in zip(w, mv) if z >= a), ZERO)
    gt = sum((p for p, z in zip(w, mv) if z > a), ZERO)
    check((a <= b) == (ge > TAIL), "quantile event")
    return dict(day=day, family=family, q=q, delta=delta, K=a, M=b, difference=a-b, p_ge=ge, p_gt=gt,
                rights=rights, at_or_above=[r.key for p, z, r in zip(w, mv, m) if p and z >= a])


def leq(a, b):
    return all(b.get(h, ZERO) >= v for h, v in a.items())


def derive(rows, fixed):
    free = {r.h for r in rows.values() if "/markowitz/" in r.key} - fixed.keys()
    cones, mixed, coverage = [], [], []
    for day, family in product(DAYS, FAMILIES):
        k, m = law(rows, day, family, fixed)
        count = dict(q=0, segments=0, systems=0, feasible=0, mixed=0)
        for q in q_samples():
            count["q"] += 1
            for left, right, active in k_segments(k, q):
                count["segments"] += 1
                for subset in heavy(q):
                    count["systems"] += 1
                    needs = [(m[j].h, active.a - m[j].a, active.b - m[j].b) for j in subset]
                    projected = project(left, right, needs, free)
                    if projected is None:
                        continue
                    count["feasible"] += 1
                    floor, delta, extra = projected
                    if extra:
                        count["mixed"] += 1
                        mixed.append(dict(limits=floor, extra=extra, day=day, family=family,
                                          q=q, span=[left, right], demands=needs))
                        continue
                    if any(leq(c["limits"], floor) for c in cones):
                        continue
                    cones = [c for c in cones if not leq(floor, c["limits"])]
                    cert = witness(rows, fixed, day, family, q, delta, floor)
                    check(cert["difference"] <= 0, cert)
                    cones.append(dict(limits=floor, witness=cert))
        coverage.append(dict(day=day, family=family, **count))
    mixed = [s for s in mixed if not any(leq(c["limits"], s["limits"]) for c in cones)]
    names = {h: sorted(r.key for r in rows.values() if r.h == h) for h in free}
    cones.sort(key=lambda c: (len(c["limits"]), sorted(names[h][0] for h in c["limits"])))
    return dict(D=D, fixed=fixed, keys=names, coverage=coverage, clauses=cones, mixed=mixed)


def assess(rows, report, caps):
    # A missing bound means D. Fixed money is never clipped to D.
    check(caps.keys() <= report["keys"].keys(), "only free Markowitz digests may have bounds")
    check(all(0 <= v <= D for v in caps.values()), "invalid upper bound")
    upper = {h: caps.get(h, D) for h in report["keys"]}
    for item in report["clauses"]:
        if leq(item["limits"], upper):
            return False, item["witness"]
    for s in report["mixed"]:
        if not leq(s["limits"], upper):
            continue
        if all(sum(upper[h]*w for h, w in a["coeff"].items()) >= a["rhs"] for a in s["extra"]):
            d = restrict(*s["span"], s["demands"], upper)
            check(d is not None, "projection")
            cert = witness(rows, report["fixed"], s["day"], s["family"], s["q"], d[0], upper)
            check(cert["difference"] <= 0, "projected failure")
            return False, cert
    return True, None


def zero_checks(rows, report):
    # Exact for an axis-only report. Any mixed clause needs its own covering analysis.
    check(not report["mixed"], "use general projection for mixed cases")
    sets = [set(c["limits"]) for c in report["clauses"]]
    relevant = sorted(set().union(*sets))
    for size in range(len(relevant)+1):
        solutions = []
        for choice in combinations(relevant, size):
            covers = all(s.intersection(choice) for s in sets)
            passes, _ = assess(rows, report, dict.fromkeys(choice, ZERO))
            check(covers == passes, "hitting set")
            if passes:
                solutions.append(choice)
        if solutions:
            return dict(size=size, sets=solutions, relevant=len(relevant))
    return None


def money(raw):
    check(type(raw) in (str, int), "use decimal strings or rational numbers, not binary floats")
    value = F(raw)
    check(value >= 0, "negative payment")
    return value


def request(rows, fixed, overrides):
    check(isinstance(overrides, dict) and overrides.keys() <= {"fixed", "upper"}, "input fields")
    check(all(isinstance(block, dict) for block in overrides.values()), "expected objects")
    pinned = fixed.copy()
    by_id = {r.h for r in rows.values()}
    for h, raw in overrides.get("fixed", {}).items():
        amount = money(raw)
        check(h in by_id and (h not in fixed or amount == fixed[h]), "unrecognized digest or T1 conflict")
        pinned[h] = amount
    upper = {h: money(v) for h, v in overrides.get("upper", {}).items()}
    report = derive(rows, pinned)
    ok, cert = assess(rows, report, upper)
    return dict(strictly_positive=ok, counterexample=cert, region=report)


def unique(pairs):
    check(len(dict(pairs)) == len(pairs), "duplicate JSON key")
    return dict(pairs)


def render(result):
    return (json.dumps(result, indent=2, sort_keys=True, default=str) + "\n").encode()


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    option = cli.add_mutually_exclusive_group(required=True)
    option.add_argument("--check", action="store_true")
    option.add_argument("--emit", type=Path, help="write the exact result to a new file")
    option.add_argument("--evaluate", type=Path, help="JSON with fixed amounts and/or individual upper bounds")
    args = cli.parse_args()
    rows, fixed = archive(pinned())
    if args.evaluate:
        data = json.loads(args.evaluate.read_bytes(), object_pairs_hook=unique)
        print(render(request(rows, fixed, data)).decode(), end="")
        return
    report = derive(rows, fixed)
    if not report["mixed"]:
        report["minimum"] = zero_checks(rows, report)
    raw = render(report)
    if args.emit:
        with args.emit.open("xb") as file:
            file.write(raw)
    else:
        check(raw == (HERE / "result.json").read_bytes(), "result.json differs")
    for record in report["coverage"]:
        print(record)
    print("axis clauses", len(report["clauses"]), "mixed", len(report["mixed"]))
    print("result.json", hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
