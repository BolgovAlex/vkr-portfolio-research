"""Cross-check exact partitions against direct calculations on rational probes."""
from itertools import product
import exact as x


def sweep():
    # Dimensionless units of epsilon. Signed Z contribution is the same in A and B.
    # This is a comparator test, not a reconstruction of P27.
    counts = dict(cases=0, boundaries=0, interiors=0, fallback=0, ties=0, mask_ties=0)
    zero = (0,0)
    for values in product((-3,0,1,3), repeat=6):
        z, a, b = [tuple(k*x.EPS for k in values[i:i+2]) for i in (0,2,4)]
        rows = x.lines_from_effects("ZAB", {"A":[z,a,zero],"B":[z,zero,b]})
        cells = x.partition(rows, {"A":1, "B":0})
        counts["cases"] += 1
        for l,r,s in cells:
            # Direct mask enumeration in integers, scaled by the denominator of t.
            for t in ((l,) if l==r else ((2*l+r)/3, (l+2*r)/3)):
                counts["boundaries" if l==r else "interiors"] += 1
                n, d = t.numerator, t.denominator
                u,v,w = [(d-n)*values[i]+n*values[i+1] for i in (0,2,4)]
                candidates = {"A": (u+v,v,u,u+v), "B": (u+w,w,u+w,u)}
                scores = {q:min(vals) for q,vals in candidates.items()}
                masks = tuple((q,tuple(m for m,y in zip("-ZAB",vals) if y==scores[q]))
                              for q,vals in candidates.items())
                pos = tuple(q for q in "AB" if scores[q]>d)
                top = max(scores.values())
                leaders = tuple(q for q in pos if scores[q]==top)
                band = tuple(q for q in pos if top-scores[q]<=d)
                win = "B" if "B" in band else "A" if "A" in band else "CDZ"
                assert (s.masks,s.eligible,s.leaders,s.band,s.winner,s.fallback) == (
                    masks,pos,leaders,band,win,not pos), (values,t,s)
                counts["fallback"] += not pos
                counts["ties"] += len(leaders)>1
                counts["mask_ties"] += any(len(ms)>1 for _,ms in masks)
    assert counts["cases"]==4096 and min(counts.values())>0
    print("Signed comparator examples",counts)


if __name__ == "__main__":
    x.check_inputs()
    sweep()
