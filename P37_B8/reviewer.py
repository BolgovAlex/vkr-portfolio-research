"""Independent exact B8 review. No B6, B7, staff probe or production code in the oracle.

Run with -B and --oracle-only before loading the candidate. --inputs additionally
checks local copies at the paths in inputs.json, relative to its parent's parent.
"""
import argparse
import hashlib
import json
import os
import subprocess
from collections import Counter
from copy import deepcopy
from fractions import Fraction as Q
from itertools import product
from math import lcm
from pathlib import Path
from random import Random

INPUT_SHA = "ab52428e8c2cb906c79a1198e3073e404753ac54a5d57198f6500c8c2b40e6b0"
SEED = 8307139
# (total_cents, H score, H mask, J score, J mask), published decimals only.
H2 = {(74150, Q("0.7072147271795863"), 7, Q("0.7444411785749192"), 7),
      (74742, Q("0.6170372029167557"), 21, Q("0.7864186889833036"), 21)}


def verify_inputs():
    root = Path(__file__).resolve().parents[1]
    raw = (root / "P37_B8" / "inputs.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == INPUT_SHA
    files = json.loads(raw)
    assert len(files) == len({x["path"] for x in files}) == 10
    for f in files:
        try:
            b = (root / f["local"]).read_bytes()
        except FileNotFoundError:
            b = subprocess.check_output(
                ["git", "show", f["revision"] + ":" + f["path"]], cwd=root,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1"}, stdin=subprocess.DEVNULL
            )
        assert hashlib.sha256(b).hexdigest() == f["sha256"], f["path"]
        assert hashlib.sha1(f"blob {len(b)}\0".encode() + b).hexdigest() == f["blob"]
        if f["path"].endswith("/h2.json"):
            public = b
    observed = set()

    def collect(d):
        if "score_and_mask_by_rule" in d:
            h, j = (d["score_and_mask_by_rule"][k] for k in ("H", "J"))
            observed.add((d["total_cents"], h["score"], h["mask_index"],
                          j["score"], j["mask_index"]))
        return d

    json.loads(public, parse_float=Q, object_hook=collect)
    assert observed == H2
    print("verified SHA256 and git blob:", len(files), "distinct published rows:", len(observed))


def pick(ids, scores, e):
    """Lot identity paired with fallback flag. Set S=0 to test coincident lots."""
    peak = max((scores[i] for i in ids), default=None)
    for i in ids:
        if scores[i] > e and peak - scores[i] <= e:
            return (i, False), peak
    return (0, True), peak


def oracle(rows, a, e, counts):
    a, e = Q(a), Q(e)
    all_ids = tuple(range(len(rows)))
    at_one = [min(y for _, y in masks) for masks in rows]
    end, _ = pick(all_ids, at_one, e)
    w = None if end[1] else end[0]
    # Convert endpoint pairs to intercept and slope in global coordinates.
    lines = [[(Q(x), Q(y-x)) for x, y in masks] for masks in rows]
    unique = {line for row in lines for line in row} | {(e, Q(0))}
    if w is not None:
        left_mask = min(lines[w], key=lambda line: line[0] + a * line[1])
        right_mask = min(lines[w], key=lambda line: sum(line))
        slope = (at_one[w]-left_mask[0]-a*left_mask[1])/(1-a) if a < 1 else Q(0)
        chord = (at_one[w]-slope, slope)
        unique.add(chord)
    # Ordered pairs include both signs of the band. With all crossings added,
    # every predicate is constant on each open cell, even for coincident lines.
    scale = lcm(*(v.denominator for line in unique for v in line))
    scaled = {line: tuple(int(z*scale) for z in line) for line in unique}
    width = int(e*scale)
    cuts = {a, Q(1)}
    for (x, v), (y, u) in product(scaled.values(), repeat=2):
        if v != u:
            for delta in (0, width):
                t = Q(y-x+delta, v-u)
                if a < t < 1:
                    cuts.add(t)
    cuts = sorted(cuts)
    cells = [(t, t, True) for t in cuts]
    cells.extend(((s+t)/2, t, False) for s, t in zip(cuts, cuts[1:]))
    counts["vertices"] += len(cuts)
    counts["open_cells"] += len(cuts)-1
    counts["fallback" if w is None else "active"] += 1
    trials = []
    hits = Counter()
    for t, right, point in cells:
        p, q = t.as_integer_ratio()
        values = {line: x*q + v*p for line, (x, v) in scaled.items()}
        scores = [min(values[line] for line in row) for row in lines]
        eps = width*q
        if w is not None:
            c, u = values[chord], min(values[left_mask], values[right_mask])
            assert c <= scores[w] <= u
            hits.update(i for i, d in enumerate(scores) if d >= c-eps)
        else:
            c = u = None
        trials.append(((right, point), scores, eps, c, u))
    keep = all_ids if w is None else tuple(sorted(hits))
    if w is not None:
        assert w in keep
        counts["point_only"] += sum(n == 1 for n in hits.values()) if a < 1 else 0
    counts["discarded"] += len(rows)-len(keep)
    events = [[], [], []]
    for cell, scores, eps, c, u in trials:
        full = pick(all_ids, scores, eps)
        assert full == pick(keep, scores, eps)  # includes the flag and the exact G
        changed = full[0] != end
        if w is None:
            lo = hi = any(d > eps for d in scores)
        else:
            def bad(ids, bound, margin):
                return (bound <= eps or
                        any(i != w and scores[i] > bound+eps for i in ids) or
                        any(i < w and scores[i] > eps and scores[i] >= bound-margin for i in ids))
            lo, hi = bad(all_ids, u, 0), bad(all_ids, c, eps)
            assert lo == bad(keep, u, 0) and hi == bad(keep, c, eps)
        assert lo <= changed <= hi
        for seq, flag in zip(events, (lo, changed, hi)):
            if flag:
                seq.append(cell)
    # Lexicographic maximum: a bad vertex beats a bad open interval ending there.
    lower, exact, upper = [max(seq, default=None) for seq in events]
    if lower == upper:
        assert exact == lower
    if lower and upper and lower[0] == upper[0] and lower[1] != upper[1]:
        counts["same_sup_different_attainment"] += 1
    left, closed = (a, True) if exact is None else (exact[0], not exact[1])
    return dict(winner=w, left=left, closed=closed, keep=keep, lower=lower, upper=upper)


def known():
    zero, half, one = Q(0), Q(1, 2), Q(1)
    w = [(5, 5)]
    # Each tuple contains input and an independently determined boundary.
    yield [], 0, 1, (None, zero, True)
    yield [], one, 1, (None, one, True)
    yield [[(1, 1)]], 0, 1, (None, zero, True)
    yield [[(4, 0)]], 0, 1, (None, Q(3, 4), True)
    yield [[(3, 1)]], 0, 1, (None, one, True)
    yield [[(1, 3)]], 0, 1, (0, zero, False)
    yield [[(0, 2), (2, 0)]], 0, 1, (None, zero, True)
    yield [[(0, 4), (4, 0)]], 0, 1, (None, Q(3, 4), True)
    yield [w, [(8, 4)]], 0, 1, (0, half, True)
    yield [[(5, 3)], w], 0, 1, (1, half, False)
    yield [[(5, 3)], w, [(6, 5)]], 0, 1, (1, zero, False)
    yield [[(5, 3)], w, [(8, 4)]], 0, 1, (1, half, True)
    yield [[(7, 6)], [(10, 7)]], 0, 1, (0, one, True)
    yield [[(5, 9), (9, 5)], [(4, 9), (9, 4)]], 0, 1, (0, zero, True)
    touch = [(3, 5), (5, 3)]
    yield [touch, w], 0, 1, (1, half, False)
    yield [touch, w], half, 1, (1, half, False)
    yield [touch, w], one, 1, (1, one, True)
    yield [w, touch, [(3, 4)], [(4, 3)], [(3, 3)]], 0, 1, (0, zero, True)
    tiny = Q(1, 2**311)
    yield [[(2*tiny, tiny)]], 0, tiny, (None, one, True)
    yield [[(1, 1+tiny)]], 0, 1, (0, zero, False)
    yield [[(0, 1+tiny)]], 0, 1, (0, one/(1+tiny), False)
    yield [[(4+tiny, 4-tiny)], w], 0, 1, (1, half, False)
    yield [[(4+tiny, 4-tiny)], w], half+tiny, 1, (1, half+tiny, True)
    yield [[(4, 4)], w, [(6, 6)]], 0, 1, (1, zero, True)
    # Changing which tied mask comes first can change U and the lower bound.
    yield [[(5, 9), (5, 7), (9, 5)], [(8, 4)]], 0, 1, (0, Q(1, 3), True)
    yield [[(5, 7), (5, 9), (9, 5)], [(8, 4)]], 0, 1, (0, Q(1, 3), True)
    yield [[(5, 9), (9, 5), (7, 5)], [(10, 6)]], 0, 1, (0, one, True)
    yield [[(5, 9), (7, 5), (9, 5)], [(10, 6)]], 0, 1, (0, one, True)


def suite():
    for case in known():
        yield "known", *case
    lines = list(product((0, 1, 2, 3), repeat=2))
    for triple in product(lines, repeat=3):
        yield "grid", [[line] for line in triple], 0, 1, None
    r = Random(SEED)
    for j in range(600):
        a = r.choice((0, 0, 1, Q(17, 25), Q(1, 3), Q(r.randrange(20), 20)))
        e = r.choice((1, Q(1, 10**9), Q(4, 7), Q(1, 3)))
        def value():
            return r.randint(-4, 14)*Q(e)/r.choice((1, 1, 2, 3, 5)) if j % 2 else r.randrange(-2, 9)
        rows = [[(value(), value()) for _ in range(r.randint(1, 4))]
                for _ in range(r.randint(1, 7))]
        yield "random", rows, a, e, None


def verify_small(solve):
    counts = Counter()
    if solve is not None:
        for missing in (None, False):
            assert solve([], 0, 1, complete=missing) is None
            assert solve(object(), 0, 1, complete=missing) is None
    for j, (kind, rows, a, e, expected) in enumerate(suite()):
        counts[kind] += 1
        ref = oracle(rows, a, e, counts)
        if expected is not None:
            assert (ref["winner"], ref["left"], ref["closed"]) == expected, (j, ref)
        if j == 11:
            assert ref["lower"] == (Q(1, 2), False) and ref["upper"] == (Q(1, 2), True)
        if j == 13:
            assert ref["lower"] is None and ref["upper"] == (Q(3, 5), False)
        if j == 17:
            assert ref["keep"] == (0, 1, 2, 3)
        if 24 <= j <= 27:
            assert ref["lower"] == ((Q(1, 4), Q(1, 3), Q(1, 2), Q(1))[j-24], False)
        if solve is not None:
            got = solve(deepcopy(rows), a, e, complete=True)
            assert all(got[k] == v for k, v in ref.items()), (j, rows, a, e, ref, got)
            assert got["winner"] is None or type(got["winner"]) is int
            assert type(got["left"]) is Q and type(got["closed"]) is bool
            assert type(got["keep"]) is tuple and all(type(i) is int for i in got["keep"])
            for side in ("lower", "upper"):
                bound = got[side]
                assert bound is None or (type(bound) is tuple and type(bound[0]) is Q
                                         and type(bound[1]) is bool)
    print("seed", SEED, "candidate", solve is not None, json.dumps(counts, sort_keys=True))


def published():
    (_, x, _, y, _), (_, u, _, v, _) = sorted(H2)
    d = (v-u)-(y-x)
    exact_tie = (x-u)/d
    band_edge = (x-u-Q(1, 10**9))/d
    assert exact_tie == Q(450887621314153, 660775173356075)
    assert band_edge == Q(450887616314153, 660775173356075)
    print("rounded two-row illustration only: equality", exact_tie, "band", band_edge)


def families():
    # Synthetic formulas only. Units: multiples of e, scaled by s.
    # q, w, k and fillers. q dominates each filler by endpoint comparison.
    # Hence G=max(w,k) and the top-key q is eligible iff both w-q,k-q <= e.
    s = 2**21
    for level in (2, 4):
        kept = 3
        potential = 0
        for i in range(472801):
            x, y = level*s+i, (level-1)*s-i
            assert x <= 5*s and y <= 3*s and x > y
            kept += x >= 4*s
            potential += i < 2**18
        assert kept == (3 if level == 2 else 472804) and potential == 2**18
        q, w, k = [(5, 3)], [(5, 5)], [(Q(23, 4), Q(19, 4))]
        proof = oracle([q, w, k], 0, 1, Counter())
        assert proof == dict(winner=1, left=Q(1, 4), closed=False, keep=(0, 1, 2),
                             lower=(Q(0), True), upper=(Q(1, 2), True))
        print("predicted from endpoints", level, "rows", 472804, "kept", kept,
              "left 1/4 open, lower 0 attained, upper 1/2 attained")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    args = argparse.ArgumentParser()
    args.add_argument("--oracle-only", action="store_true")
    args.add_argument("--inputs", action="store_true")
    args = args.parse_args()
    if args.inputs:
        verify_inputs()
    published()
    families()
    if args.oracle_only:
        verify_small(None)
    else:
        from screen import solve_small
        verify_small(solve_small)


if __name__ == "__main__":
    main()

