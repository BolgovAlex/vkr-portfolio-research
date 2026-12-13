"""Synthetic diagnostics for the question in B7. No archive or market data."""
from itertools import product
from fractions import Fraction as Q
from math import fsum, nextafter


def select(values, e):
    if not values or max(values) <= e:
        return None
    top = max(values)
    # Rows are in order of increasing priority key. None means fallback.
    return next(i for i, d in enumerate(values) if d > e and top-d <= e)


def changes_at_corner(values, e, r):
    # Witnesses for low dimensions. This is not a continuous proof.
    w = select(values, e)
    return any(select(test, e) != w
               for test in product(*[(x-r, x+r) for x in values]))


def changes_by_events(values, e, r):
    w = select(values, e)
    if w is None:
        return any(x+r > e for x in values)
    dw = values[w]
    if dw-r <= e or any(x+r > dw-r+e for i,x in enumerate(values) if i != w):
        return True
    if w == 0:
        return False
    a = max(values[:w])
    return a+r > e and max(values)-r <= a+r+e


def check():
    # e = 2 units. Half-integer radii are represented by doubling all values.
    cases = changes = 0
    for n in range(5):
        for v in product(range(-2, 15, 2), repeat=n):
            for r in range(7):
                flag = changes_by_events(v, 4, r)
                assert flag == changes_at_corner(v, 4, r), (v, r)
                cases += 1
                changes += flag
    print("corner probes", cases, "changed", changes)
    # Strict threshold, inclusive band and a strictly better key.
    for scores, e, r, change in (((6,),2,4,True), ((6,4),2,2,False),
                                 ((4,8),2,1,True), ((4,6),4,0,False),
                                 ((4,),4,0,False), ((4,),4,1,True), ((10,),2,2,False)):
        assert changes_by_events(scores,e,r) == change
    # Compare exact dyadic evaluation to the specified fsum-minus-max order.
    # These are examples at the level of score evaluation only.
    for x, y, expected in ((1.0, nextafter(1e-9,0.0), (False,True)),
                           (32.0, nextafter(1e-9,1.0), (True,False))):
        contrib = (x, y)
        exact = tuple(map(Q.from_float,contrib))
        worst = min(sum(exact), *exact)
        rounded = fsum(contrib) - max(contrib)
        pair = (worst > Q(1,10**9), rounded > 1e-9)
        assert pair == expected
        print("score", x.hex(), y.hex(), "exact", worst, "machine", repr(rounded), pair)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    check()
