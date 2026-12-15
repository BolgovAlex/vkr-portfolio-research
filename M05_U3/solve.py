"""M05-U3, exact paired VaR99 on pinned development aggregates. No trades."""
import argparse
import csv
from fractions import Fraction as Q
import hashlib
import io
from itertools import combinations, pairwise, product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = "b286bea32fb47196a84be9c80ddb4ecbe02a5b3e7742d8edc8a047dee91f6c1e"
PLAN = "4a324716fa261f90d6395344c14f7663a72ec35e99d87d4442ccae953e5c1e74"
COPIES = {"f434111fe22c259a61ba0f2f3e01042a452af96c": "base",
          "71870ae072f8fef4ba9203a6400d6c0b6693902b": "t1",
          "77dbd56d1c421006c0354d3fedf044d20d549757": "ctrl",
          "f0a92a1a4d801b5cc19794c49a94156f731ea353": "hq"}
CAPS = "research/algorithm_growth/annual_joint_caps/"
T1 = "research/algorithm_growth/m05_t1_r10/evidence/"
POST = "research/hq_reviews/r11/review/post.py"
DATES = ("2017-03-31", "2018-04-30", "2020-12-31")
FAMILIES = {"series": ["pair_12", "pair_34"], "separated": ["pair_13", "pair_24"]}
METHODS = ("kelly", "markowitz")
W = (1, 4, 4)
EPS, TAIL = Q(1, 100), Q(1, 100)
DSTAR = Q("2303.957476")
ZERO, ONE = Q(0), Q(1)


def check(test, why):
    if not test:
        raise ValueError(why)


def pinned():
    raw = (HERE / "inputs.json").read_bytes()
    check(hashlib.sha256(raw).hexdigest() == MANIFEST, "inputs.json")
    check(hashlib.sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest() == PLAN, "protocol")
    data = {}
    for entry in json.loads(raw):
        path, rev = entry["path"], entry["revision"]
        folder = ROOT.parent / COPIES[rev] if rev in COPIES else ROOT
        local = folder / path
        if not local.is_file():
            local = ROOT / path
        if local.is_file():
            b = local.read_bytes()
        else:
            b = subprocess.check_output(["git", "show", rev + ":" + path], cwd=ROOT,
                                        env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))
        check(hashlib.sha256(b).hexdigest() == entry["sha256"], path)
        check(hashlib.sha1(f"blob {len(b)}\0".encode() + b).hexdigest() == entry["blob"], path)
        check(path not in data, path)
        data[path] = b
    check(len(data) == 16, "incomplete manifest")
    return data


def baseline(data):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        for path, raw in data.items():
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)
        out = subprocess.check_output([sys.executable, "-B", str(root / POST), work, work, work],
                                      cwd=work)
        check(out.splitlines()[-1] == b"PASS fixed scenarios only", "post.py")
        return out.replace(b"\r\n", b"\n")


def inputs(data, verbose=True):
    p = json.loads(data[CAPS + "protocol.json"])
    check(p["families"] == FAMILIES and p["profiles"]["conservative"]["confidence"] == "99/100", "law")
    rows = list(csv.DictReader(io.StringIO(data["M05_U2/classification.csv"].decode())))
    books = {r["key"]: r for r in rows}
    keys = {f"{day}/{j}/{m}/{mask}" for day, j, m, mask in product(DATES, range(3), METHODS, p["access"])}
    check(len(rows) == 90 and keys == set(books), "90 keys")
    t, rv = (json.loads(data[T1 + file]) for file in ("results.json", "independent-review.json"))
    check(t["status"] == rv["status"] == "VERIFIED" and rv["canonical_trace_pins_verified"], "T1")
    check(hashlib.sha256(data[T1 + "independent-review.json"]).hexdigest() ==
          t["independent_review_sha256"], "T1 receipt")
    known = set()
    for entry in t["results"]:
        name = entry["book"]
        key = DATES[1] + "/0/" + name.replace("-", "/")
        book, witness = books[key], rv["books"][name]
        check(entry["trace_sha256"] == witness["trace_sha256"] == book["trace_sha256"], key)
        check(entry["witness_sha256"] == witness["witness_sha256"], key)
        check(Q(entry["dividend_receivables_usd"]) == Q(witness["rights"]) == 0, key)
        check(Q(entry["settled_cash_usd"]) + Q(book["E"]) == Q(entry["nav_usd"]) == Q(book["nav"]), key)
        check(entry["terminal"] == "2019-05-01" and entry["open_claims"] == 0, key)
        known.add(book["trace_sha256"])
    ids = {m: {r["trace_sha256"] for key, r in books.items() if key.split("/")[2] == m} for m in METHODS}
    k, m = ids.values()
    check(len(k | m) == 85 and len(known) == len(t["results"]) == 3, "id counts")
    check(not (k & m), "shared digest: opposing corners are not licensed")
    lines, seen, left = {}, {}, []
    for key, r in books.items():
        code = r["trace_sha256"]
        e, loss = Q(r["E"]), Q(r["L"])
        check(e >= 0 and loss + Q(r["nav"]) == 100000, key)
        a, b = loss + e / 5, 4 * e / 5
        check(seen.setdefault(code, (a, b)) == (a, b), code)
        slack = 10000 - a - EPS * b
        check(slack == Q(r["t"]) >= 0 and Q(r["cap"]) >= DSTAR, key)
        if code not in known:
            left.append((slack, key))
        lines[key] = (a, b, int(code not in known))
    check(len(left) == 87 and len(set(seen) - known) == 82, "unknown")
    check(min(left) == (DSTAR, "2018-04-30/0/kelly/base"), "conditional ceiling")
    if verbose:
        print("K, M, shared, unknown K, unknown M:", len(k), len(m), len(k & m), len(k-known), len(m-known))
    return lines


def q_samples():
    # A pure base or pure pair tail can equal 1%. A mixed tail is >= 1/18.
    def sums(values):
        s = {0}
        for v in values:
            s |= {n + v for n in s}
        return s - {0}
    points = sorted({ZERO, ONE} | {1 - 9 * TAIL / n for n in sums(W)}
                    | {18 * TAIL / n for n in sums(W * 2)})
    for a, b in pairwise(points):
        yield (a, a, "[]", a)
        yield (a, b, "()", (a + b) / 2)
    yield (ONE, ONE, "[]", ONE)


def law(lines, day, family):
    return tuple(tuple((lines[f"{day}/{j}/{m}/{mask}"], w, mask == "base")
                       for j, w in enumerate(W) for mask in ("base", *FAMILIES[family]))
                 for m in METHODS)


def quantile(atoms, q, delta, extra):
    # A tail exceeds 1% iff its base part or its pair part exceeds 1%.
    values = {True: [], False: []}
    for (a, b, unknown), weight, base in atoms:
        values[base].extend([a + b * delta + unknown * extra] * weight)
    candidates = []
    for base, mass, count in ((True, 1-q, 9), (False, q, 18)):
        if mass:
            index = (count * TAIL) // mass
            if index < count:
                candidates.append(sorted(values[base], reverse=True)[index])
    return max(candidates)


def pair(atoms, q, delta, rk, rm):
    return (quantile(atoms[0], q, delta, rk), quantile(atoms[1], q, delta, rm))


def cuts(atoms, start, end):
    # Intersections on a segment (delta, R_K, R_M) parameterized by t in [0,1].
    points = {ZERO, ONE}
    for j, pool in enumerate(atoms, 1):
        segment = [(a + b * start[0] + u * start[j], a + b * end[0] + u * end[j])
                   for (a, b, u), _, _ in pool]
        for (x0, x1), (y0, y1) in combinations(segment, 2):
            if (x0-y0) * (x1-y1) < 0:
                points.add((x0-y0) / (x0-y0-x1+y1))
    return sorted(points)


def grid(atoms, D):
    knots = {ZERO}
    for rk, rm in ((ZERO, D), (D, ZERO)):
        for t in cuts(atoms, (-EPS, rk, rm), (EPS, rk, rm)):
            knots.add(-EPS + 2 * EPS * t)
    return sorted(knots)


def difference(km):
    return km[0] - km[1]


def zero_witness(atoms, q, D, left, right):
    start, end = (left, ZERO, D), (right, D, ZERO)

    def evaluate(t):
        point = tuple(a + (b-a)*t for a, b in zip(start, end))
        return difference(pair(atoms, q, *point))

    prev, val = ZERO, evaluate(ZERO)
    if not val:
        return ZERO
    for t in cuts(atoms, start, end)[1:]:
        nxt = evaluate(t)
        if nxt >= 0:
            root = prev - val * (t-prev) / (nxt-val)
            check(0 <= root <= 1 and not evaluate(root), "zero witness")
            return root
        prev, val = t, nxt
    raise ValueError("unbracketed zero")


def sign(low, high):
    check(low <= high, "reversed interval")
    if low > 0:
        return "+"
    if high < 0:
        return "-"
    if low == high:
        return "0"
    if low == 0:
        return "+0"
    return "-0" if high == 0 else "+-"


def band(atoms, q, D, knots):
    return [(x, *pair(atoms, q, x, ZERO, D), *pair(atoms, q, x, D, ZERO)) for x in knots]


def summarize(atoms, q, D, curve):
    lower = min((k-m, x, k, m) for x, k, m, _, _ in curve)
    upper = max((k-m, x, k, m) for x, _, _, k, m in curve)
    lo, xl, kl, ml = lower
    hi, xh, kh, mh = upper
    z = zero_witness(atoms, q, D, xl, xh) if lo <= 0 <= hi else ""
    # Diagnostic only: subtracting separately optimized risks uses opposite errors.
    outer_lo = curve[0][1] - curve[-1][2]
    outer_hi = curve[-1][3] - curve[0][4]
    check(outer_lo <= lo <= hi <= outer_hi, "outer bounds")
    return (lo, hi, sign(lo, hi), xl, xh, kl, ml, kh, mh, z, outer_lo, outer_hi)


def rows(lines):
    for day, family, D in product(DATES, FAMILIES, (ZERO, DSTAR)):
        atoms = law(lines, day, family)
        knots = grid(atoms, D)
        cells = []
        for l, r, brackets, q in q_samples():
            curve = band(atoms, q, D, knots)
            summary = summarize(atoms, q, D, curve)
            if cells and cells[-1][3:] == (curve, summary):
                l, _, prev, _, _ = cells.pop()
                brackets = prev[0] + brackets[1]
            cells.append((l, r, brackets, curve, summary))
        for l, r, brackets, curve, summary in cells:
            q = (l + r) / 2
            check(curve == band(atoms, q, D, knots), "merged curve")
            check(summary == summarize(atoms, q, D, curve), "merged witnesses")
            yield (day, family, D, l, r, brackets, q, *summary), curve


def controls(lines):
    atoms = law(lines, DATES[1], "separated")
    q = Q(1, 2)
    for x, low, high in ((-EPS, "989.632953", "1901.394577"), (EPS, "1040.529113", "1956.552977")):
        check(difference(pair(atoms, q, x, ZERO, DSTAR)) == Q(low), "lower control")
        check(difference(pair(atoms, q, x, DSTAR, ZERO)) == Q(high), "upper control")
    # Synthetic additive shift: the true paired gap stays at +1. The exposures
    # are the same, all masks except base increase both losses by two.
    synthetic = tuple(tuple(((Q(200 + c + (0 if base else 2)), Q(800), 0), w, base)
                            for w in W for base in (True, False, False)) for c in (1, 0))
    for _, _, _, q in q_samples():
        for x in (-EPS, ZERO, EPS):
            check(difference(pair(synthetic, q, x, ZERO, ZERO)) == 1, "matched")
    check(pair(synthetic, q, -EPS, ZERO, ZERO)[0] - pair(synthetic, q, EPS, ZERO, ZERO)[1] == -15,
          "opposite errors")
    check(pair(synthetic, ZERO, ZERO, ZERO, ZERO)[0] - pair(synthetic, ONE, ZERO, ZERO, ZERO)[1] == -1,
          "different laws")
    # A single common free hash: one light atom is shared by the methods.
    # Other atoms below are fixed. Checking just r=0 and r=D misses the maximum.
    for r, value in ((0, -1), (1, 0), (2, 0), (3, -1)):
        gap = []
        for baseline, other in ((0, 2), (1, 3)):
            pool = tuple(((Q(r if j == 0 and i == 1 else other if j == 0 and i == 2 else baseline),
                            ZERO, 0), w, i == 0) for j, w in enumerate(W) for i in range(3))
            gap.append(quantile(pool, Q(9, 50), ZERO, ZERO))
        check(difference(gap) == value, "shared-hash counterexample")
    check([sign(*a) for a in ((0, 0), (0, 1), (-1, 0), (-1, 1))] == ["0", "+0", "-0", "+-"], "ties")


def archive_examples(lines):
    atoms = law(lines, DATES[1], "separated")
    edge, half = Q(9, 50), Q(1, 2)
    a = pair(atoms, edge, ZERO, ZERO, ZERO)
    b = pair(atoms, half, ZERO, ZERO, ZERO)
    check(difference(a) == Q("1604.487412") and difference(b) == Q("1339.567398"), "correct pairing")
    check(a[0] - b[1] == Q("-374.983699"), "unpaired q reversal")
    altered = lines.copy()
    key = DATES[1] + "/0/markowitz/base"
    intercept, slope, unknown = altered[key]
    check(unknown and ZERO < difference(a) < DSTAR, "one-free-coordinate witness")
    altered[key] = (intercept + difference(a), slope, unknown)
    at_zero = pair(law(altered, DATES[1], "separated"), edge, ZERO, ZERO, ZERO)
    check(at_zero == (Q("7627.846684"),) * 2, "attained zero")
    for q, expected in ((edge, ("-726.171744", "3935.146568")),
                        (half, ("989.632953", "1956.552977")),
                        (Q(91, 100), ("1231.834506", "1423.316111")),
                        (ONE, ("1231.834506", "1423.316111"))):
        c = band(atoms, q, DSTAR, grid(atoms, DSTAR))
        check(summarize(atoms, q, DSTAR, c)[:2] == tuple(map(Q, expected)), q)


def witnesses(lines, day, family, D, q):
    """Report exact endpoint and zero certificates at a requested common q."""
    check(day in DATES and family in FAMILIES and D in (ZERO, DSTAR) and 0 <= q <= 1, "query")
    group = law(lines, day, family)
    c = band(group, q, D, grid(group, D))
    lo, hi, _, xl, xh, _, _, _, _, z, _, _ = summarize(group, q, D, c)
    out = dict(day=day, family=family, D=D, q=q)
    for label, t, target in (("low", ZERO, lo), ("high", ONE, hi), ("tie", z, ZERO)):
        if t == "":
            continue
        x, rk, rm = xl + t * (xh - xl), D*t, D*(1-t)
        v = pair(group, q, x, rk, rm)
        check(difference(v) == target, label)
        cert = dict(delta=x, difference=target)
        for method, extra, var in zip(METHODS, (rk, rm), v):
            gt, at, active = ZERO, ZERO, []
            for j, mask in product(range(3), ["base", *FAMILIES[family]]):
                mass = Q(W[j], 9) * (1-q if mask == "base" else q/2)
                if mass == 0:
                    continue
                key = f"{day}/{j}/{method}/{mask}"
                a, b, u = lines[key]
                loss = a + b*x + u*extra
                if loss == var:
                    at += mass
                    active.append(key)
                elif loss > var:
                    gt += mass
            check(gt <= TAIL < gt + at, (key, q, x, target))
            cert[method] = dict(R_on_unknown=extra, VaR99=var, at=active, p_gt=gt, p_ge=gt+at)
        out[label] = cert
    return out


def unions(intervals):
    merged = []
    for lo, hi in sorted(intervals):
        if not merged or lo > merged[-1][1]:
            merged.append([lo, hi])
        else:
            merged[-1][1] = max(merged[-1][1], hi)
    return merged

def generate(data):
    lines = inputs(data)
    controls(lines)
    archive_examples(lines)
    groups = {}
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow("day family D left right brackets q low high sign delta_low delta_high "
                    "K_low M_low K_high M_high zero_t loose_low loose_high".split())
    curves, changed, zeros = [], 0, 0
    for row, curve in rows(lines):
        writer.writerow(row)
        groups.setdefault(row[:3], []).append(row[7:9])
        check(all((b[1]-b[2] <= b[3]-b[4]) for b in curve), "corner order")
        witnesses(lines, *row[:3], row[6])
        curves.append(json.dumps(curve, default=str, separators=(",", ":")))
        changed += row[9] != sign(*row[-2:])
        zeros += row[-3] != ""
    print("ranges, zeros, different loose classifications:", len(curves), zeros, changed)
    for day, family, D in groups:
        for _, _, _, q in q_samples():
            witnesses(lines, day, family, D, q)
    by_law = [{"day": day, "family": family, "D": D, "union": unions(v)}
              for (day, family, D), v in groups.items()]
    return {"ranges.csv": stream.getvalue().encode(),
            "unions.json": (json.dumps(by_law, indent=2, default=str) + "\n").encode(),
            "bands.json": ("[\n" + ",\n".join(curves) + "\n]\n").encode()}


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--emit", type=Path, help="write generated files to a new directory")
    action.add_argument("--query", nargs=4, metavar=("day", "family", "D", "q"))
    args = cli.parse_args()
    data = pinned()
    if args.query:
        day, family, D, q = args.query
        print(json.dumps(witnesses(inputs(data, False), day, family, Q(D), Q(q)), default=str, indent=2))
        return
    post = baseline(data)
    files = {"hq.txt": post, **generate(data)}
    if args.emit:
        args.emit.mkdir()
    for file, payload in files.items():
        if args.check:
            check(payload == (HERE / file).read_bytes(), file)
        else:
            (args.emit / file).write_bytes(payload)
        print(file, hashlib.sha256(payload).hexdigest())
    print("PASS M05-U3, fixed scenarios and two conditional slices only")


if __name__ == "__main__":
    main()
