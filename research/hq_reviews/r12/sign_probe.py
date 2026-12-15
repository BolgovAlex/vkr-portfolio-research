"""Exact finite checks of the U4 conjecture on the frozen U2 rows. No trades."""
from collections import defaultdict
from fractions import Fraction as Q
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path
import csv
import io
import json
import sys

EPS, D = Q(1, 100), Q("2303.957476")
DAYS = ("2017-03-31", "2018-04-30", "2020-12-31")
FAMILIES = {"series": ("base", "pair_12", "pair_34"),
            "separated": ("base", "pair_13", "pair_24")}
# Amounts at which a strict inequality fails, in millionths of a dollar.
SINGLE = {"A/base":2077414896, "A/pair_12":1845052312, "A/pair_13":1937626481,
          "A/pair_24":1422167432, "A/pair_34":2196063017, "B/base":1577785732,
          "B/pair_13":1819987285, "B/pair_34":1247653981, "C/pair_12":446996913}
PAIR = {"B/pair_12":2256036189, "B/pair_34":543278966}


def check(condition, name):
    if not condition:
        raise ValueError(name)


def read(path, pin):
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == pin, path)
    return raw


def books(u2, t1):
    raw = read(u2 / "M05_U2/classification.csv",
               "85a73751e13347c02203293de428fb5f9c613c9e567ae02689f92756a4e52599")
    t = json.loads(read(t1 / "research/algorithm_growth/m05_t1_r10/evidence/results.json",
                        "9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58"))
    fixed = {r["trace_sha256"] for r in t["results"] if Q(r["dividend_receivables_usd"]) == 0}
    out, hashes, names, per_method = {}, {}, {}, defaultdict(set)
    for r in csv.DictReader(io.StringIO(raw.decode())):
        origin, mode, method, mask = r["key"].split("/")
        day = "ABC"[DAYS.index(origin)]
        h = r["trace_sha256"]
        line = Q(r["L"]) + Q(r["E"])/5, Q(r["E"])*4/5
        check(hashes.setdefault(h, line) == line and Q(r["L"])+Q(r["nav"]) == 100000, h)
        per_method[method].add(h)
        key = (day, method, int(mode), mask)
        check(key not in out, key)
        out[key] = (line, h)
        if mode == "0" and method == "markowitz":
            names[day + "/" + mask] = h
    check(len(out) == 90 and len(hashes) == 85 and len(fixed) == 3 and fixed <= hashes.keys(), "scope")
    check(not per_method["kelly"].intersection(per_method["markowitz"]), "shared hash")
    check(len(names) == 15 and len(set(names.values())) == 13, "aliases in mode 0")
    controls = {names[n] for n in SINGLE | PAIR}
    check(len(controls) == 10 and fixed.isdisjoint(controls), "names")
    return out, fixed, names


def probes(points):
    grid = sorted(points)
    return sorted(points | {(x+y)/2 for x, y in zip(grid, grid[1:])})


def weights():
    # Weight is (a+b*q)/18. Test every change of the 1% tail for every subset.
    coeff = [(2*w, -2*w) if j == 0 else (0, w) for w in (1, 4, 4) for j in range(3)]
    cuts = {Q(0), Q(1)}
    for bits in product(range(2), repeat=9):
        a, b = [sum(bit*c[j] for bit, c in zip(bits, coeff)) for j in (0, 1)]
        if b and 0 < (x := (18*EPS-a)/b) < 1:
            cuts.add(x)
    return {q: [(a+b*q)/18 for a, b in coeff] for q in probes(cuts)}


def at(lines, delta):
    return [a + b*delta for a, b in lines]


def value(losses, probs):
    # Descend from the largest loss. Exactly 1% in the upper tail is insufficient.
    s = Q(0)
    for loss, p in sorted(zip(losses, probs), reverse=True):
        s += p
        if s > EPS:
            return loss
    raise ValueError("mass")


def scenario(out, day, family, limits, default, strict):
    paths = [(i, m) for i in range(3) for m in FAMILIES[family]]
    k = [out[day, "kelly", i, m][0] for i, m in paths]
    m, opened = [], []
    for i, mask in paths:
        (a, b), h = out[day, "markowitz", i, mask]
        m.append((a + limits.get(h, default), b))
        opened.append(h in strict)
    return k, m, opened


def trials(out, fixed, names, restriction, grids, upper):
    # At open limits an equality cannot contribute to the >= tail.
    strict = {names[n]: Q(v, 10**6) for n, v in restriction.items()}
    limits = {h: Q(0) for h in fixed} | strict
    for day, family in product("ABC", FAMILIES):
        k, m, opened = scenario(out, day, family, limits, D if upper else 0, strict if upper else {})
        cuts = {-EPS, EPS}
        for (a, b), (c, e) in combinations(k + m, 2):
            if b != e and -EPS < (d := (c-a)/(b-e)) < EPS:
                cuts.add(d)
        for d in probes(cuts):
            kl, ml = at(k, d), at(m, d)
            for q, p in grids.items():
                target = value(kl, p)
                tail = sum(w for w, x, o in zip(p, ml, opened)
                           if x > target or (x == target and not o))
                yield tail, (day, family, q, d, target, value(ml, p))


def main(u2, t1):
    out, fixed, names = books(u2, t1)
    w = weights()
    check(len(w) == 41, "q partition")
    for term in PAIR:
        n = 0
        for tail, x in trials(out, fixed, names, SINGLE | {term: PAIR[term]}, w, True):
            check(tail <= EPS, ("insufficient", term, x))
            n += 1
        print("sufficient", term, n)
    for constraint in [{k: v} for k, v in SINGLE.items()] + [PAIR]:
        # Other unknown claims are exactly zero in these necessity witnesses.
        found = next((x for tail, x in trials(out, fixed, names, constraint, w, False) if tail > EPS), None)
        check(found is not None, ("redundant", constraint))
        day, family, q, d, k, m = found
        check(m >= k, "witness")
        print("necessary", "+".join(constraint), day, family, str(q), str(d), "delta", k-m)
    q = Q(27, 200)
    prob = [Q(wt, 9)*p for wt in (1, 4, 4) for p in (1-q, q/2, q/2)]
    for x, y, ans in ((D, 0, "543.278966"), (0, Q("1247.653980"), "1577.785732"),
                      (D, Q("1247.653980"), "-47.921287"), (Q("2256.036189"), Q("543.278966"), "0")):
        r = {names["B/pair_12"]: x, names["B/pair_34"]: y}
        k, m, _ = scenario(out, "B", "series", r, 0, {})
        gap = value(at(k, -EPS), prob) - value(at(m, -EPS), prob)
        print("B", x, y, "delta", gap)
        check(gap == Q(ans), "joint")
    print("PASS conditional boxes only")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
