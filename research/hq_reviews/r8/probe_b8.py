"""Exact small fixtures for B8. Only synthetic rational mask lines.

Each row contains (score at t=0, score at t=1) for every fixed mask.
Input order is total priority. None denotes a fallback. This deliberately
slow partition is a reference for small tests, not the C3 calculation.
"""
from fractions import Fraction as Q
from itertools import combinations
from random import Random


def value(line, t):
    x, y = line
    return x+(y-x)*t


def gap(lines, t):
    return min(value(l, t) for l in lines)


def choose(rows, t, e):
    scores = [(i, gap(lines, t)) for i, lines in rows.items()]
    if not scores:
        return None
    peak = max(x for _, x in scores)
    return min((i for i, x in scores if x > e and peak-x <= e), default=None)


def probes(rows, a, e):
    # All knees, band crossings and threshold events. Keep isolated contacts.
    lines = set(line for masks in rows.values() for line in masks)
    lines.add((e, e))
    cuts = {a, Q(1)}
    for (x,y),(u,v) in combinations(sorted(lines), 2):
        speed = (y-x)-(v-u)
        if speed:
            for margin in (-e,0,e):
                t = Q(margin-x+u, speed)
                if a <= t <= 1:
                    cuts.add(t)
    cuts = sorted(cuts)
    return sorted(set(cuts) | {(x+y)/2 for x,y in zip(cuts,cuts[1:])})


def component(rows, a, e):
    ts = probes(rows, a, e)
    w = choose(rows, Q(1), e)
    for k in reversed(range(len(ts)-1)):
        if choose(rows, ts[k], e) != w:
            return (ts[k], False) if k%2 == 0 else (ts[k+1],True)
    return a, True


def reach(lines, chord, e):
    # Closed interval D_i >= chord(w) - e, in local coordinates on [0,1].
    lo, hi = Q(0), Q(1)
    for x,y in lines:
        left, right = x-chord[0]+e, y-chord[1]+e
        if left < 0 and right < 0:
            return None
        if left < 0:
            lo = max(lo,Q(-left, right-left))
        if right < 0:
            hi = min(hi,Q(left, left-right))
    return (lo,hi) if lo <= hi else None


def verify(rows, a, e, target=None):
    original = component(rows,a,e)
    if target is not None:
        assert original == target, (original,target)
    w = choose(rows,Q(1),e)
    if w is None:
        return 0,0,0
    chord = (gap(rows[w],a),gap(rows[w],Q(1)))
    keep = {}
    for i,ls in rows.items():
        local = [(value(l,a),l[1]) for l in ls]
        hit = reach(local,chord,e)
        if hit is not None:
            keep[i] = ls
    assert w in keep
    assert component(keep,a,e) == original
    count = 0
    for t in probes(rows,a,e):
        full = choose(rows,t,e)
        assert full == choose(keep,t,e)
        d = gap(rows[w],t)
        rivals = [(i,gap(lines,t)) for i,lines in rows.items() if i != w]
        forced = d <= e or any(x > d+e for i,x in rivals)
        lower = forced or any(i < w and x > e and x >= d for i,x in rivals)
        upper = forced or any(i < w and x > e and x >= d-e for i,x in rivals)
        assert lower <= (full != w) <= upper
        count += 1
    return count,len(rows),len(rows)-len(keep)


def main():
    e, zero, half = Q(1),Q(0),Q(1,2)
    flat = [(5,5)]
    # A lower-priority alternative can raise the maximum and protect w.
    examples = [
        ({0:flat,1:[(8,4)]}, (half,True)),
        ({0:[(5,3)],1:flat}, (half,False)),
        ({0:[(5,3)],1:flat,2:[(6,5)]}, (zero,False)),
        ({0:[(Q(7,2),Q(9,2)),(Q(9,2),Q(7,2))],1:flat}, (half,False)),
        ({0:[(5,7),(7,5)],1:[(2,3)]}, (zero,True)),
        ({0:[(7,6)],1:[(10,7)]}, (Q(1),True)),
        ({0:[(4,0)]}, (Q(3,4),True)),
        ({},(zero,True)),
    ]
    for rows, target in examples:
        verify(rows,zero,e,target)
    rng = Random(37801)
    total = [0,0,0]
    for _ in range(400):
        rows = {i:[(rng.randint(-2,10),rng.randint(-2,10)) for j in range(rng.randint(1,3))]
                for i in range(rng.randint(2,6))}
        a = rng.choice((Q(0),Q(1,2),Q(17,25)))
        for k,x in enumerate(verify(rows,a,e)):
            total[k] += x
    print("known",len(examples),"random",400,"active-path probes, rows, discarded",*total)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    main()
