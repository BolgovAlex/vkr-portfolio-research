"""Exact T2 checks for ES99 sensitivity to unmatched regime-mask couplings.

Usage: python -I -B es_review.py SOL
SOL is b128e145b3b15314a91aa1e424b58bc69bde0749, coupling.py is read-only.
No trades. All loss amounts in USD. Half L1 over the two probability matrices is TV.
"""
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
from itertools import product
import runpy
import sys

if not __debug__:
    raise SystemExit("Run without -O")

source = Path(__file__).with_name("coupling.py")
assert sha256(source.read_bytes()).hexdigest() == "a083178aa27ed439a55febdb8d6364bb57abaa253d587e4ffe1b88a0df451884"
base = runpy.run_path(str(source))
rows = base["read"](Path(sys.argv[1]))
T, A, K, M = [base[k] for k in ("T", "A", "K", "M")]
Z, ONE = F(0), F(1)
EXP = {"series": (F(473281142, 42818930575), F(124051636049, 589263257250)),
       "separated": (F(1285998259, 111127509200), F(788892866, 49508715775))}


def es(x, name, law, d):
    terms = [(x(name, i, j, d, 1), law[i][j]) for i, j in product(range(3), repeat=2)]
    # Dual form of the mean of the worst T probability, splitting tied atoms.
    return min(u + sum(w*max(Z, v-u) for v, w in terms)/T for u, _ in terms)


def extend(q, H, L):
    # Rows 1 and 2 have equal mass. Splitting each residual column evenly
    # realizes the smallest possible full TV for a prescribed pair of row 0's.
    r = (A-H-L, L, H)
    tail = tuple((w-a)/2 for w, a in zip(base["marginals"](q), r))
    law = (r, tail, tail)
    base["validate"](law, q)
    return law


def tv(p, r):
    return sum(abs(a-b) for u, v in zip(p, r) for a, b in zip(u, v))/2


def check_other(day, family):
    x, var = base["groups"](rows, day, family)
    # K has at least A>T mass no lower than this minimum. M never exceeds its max.
    bound = min(x(K, 0, j, d, 0)-x(M, i, k, d, 1)
                for i, j, k, d in product(range(3), range(3), range(3), (-T, T)))
    assert bound > 0
    print(day, family, "unconditional ES lower bound", base["usd"](bound))


def check_B(family):
    x, var = base["groups"](rows, "B", family)
    masks = base["FAMILIES"][family]
    assert all(r == 0 for (c, *_), (_, _, r) in rows.items() if c == "B")
    assert min(rows["B", 0, K, m][1] for m in masks) > max(rows["B", 0, M, m][1] for m in masks)
    for n, d in product((K, M), (-T, T)):
        l, b, h = [x(n, 0, j, d, 0) for j in (1, 0, 2)]
        assert h > b > l > max(x(n, i, j, d, 1) for i in (1, 2) for j in range(3))

    # Any top-tail average for K has larger slope in d than any for M.
    # It suffices to check d=-1%. Denote the mode 0 losses L,base,H in ascending order.
    kl, kb, kh = [x(K, 0, j, -T, 0) for j in (1, 0, 2)]
    ml, mb, mh = [x(M, 0, j, -T, 0) for j in (1, 0, 2)]
    dl, db, dh = kl-ml, kb-mb, kh-mh
    assert 0 < dl < dh < db and kl < mh
    threshold = 2*T*dl/(mh-ml)
    # Necessary by ES_M(pM)-ES_M(pK) <= (mh-ml)*min(1,TV/(2*T)).
    # Sharp at every q>=2*A, including q=1/2.
    for q in (2*A, F(1, 2), ONE):
        p = extend(q, Z, A)
        for t, sign in ((threshold/2-F(1, 10**12), 1), (threshold/2, 0),
                        (threshold/2+F(1, 10**12), -1)):
            r = extend(q, t, A-t)
            assert tv(p, r) == 2*t
            gap = es(x, K, p, -T)-es(x, M, r, -T)
            assert gap == dl-t*(mh-ml)/T and int(gap > 0)-int(gap < 0) == sign

    # Fixed q extension. h is the raw mass of either paired mask. a,z,b are
    # normalized by T. b is the largest possible tail share of H, a is the
    # smallest possible share of H+base. z is the TV budget divided by 2*T.
    u = (mh-kl)/(kh-kl)
    qmid = 2*(A-T*u)
    qmin = 2*T*db/(mh-mb) if kb < mh else 2*(A-T*(mh-kl)/(kb-kl))
    print("B", family, "TV*", threshold, "qmin", qmin, "qmid", qmid)
    assert (threshold, qmin) == EXP[family]

    def portion(a, b):
        if b < 1:
            return (db-(db-dh)*b)/(kh-kb)
        if a <= u:
            return (dl+(dh-dl)*a)/(mh-ml)
        return (dh-(1-a)*(kb-kl))/(kh-kb)

    def verify(q, z):
        h = q/2
        a, b = min(ONE, max(Z, (A-h)/T)), min(ONE, h/T)
        # Compare over the relaxed polygon 0<=X<=b, a<=Y<=1, X<=Y of
        # normalized K tail masses X(H), Y(H+base). Both cumulative M
        # tail masses increase by at most z, with respective caps b,1.
        # Minimum is at a vertex of the piecewise-linear subdivision.
        def bound(X, Y):
            return (dl + X*(kh-kb) + Y*(kb-kl)
                    - min(b, X+z)*(mh-mb) - min(ONE, Y+z)*(mb-ml))
        cuts = {Z, ONE, a, b, b-z, ONE-z}
        value = min(bound(X, Y) for X, Y in product(cuts, repeat=2)
                    if 0 <= X <= b and a <= Y <= 1 and X <= Y)
        X, Y = min(a, max(Z, b-z)), a
        assert value == bound(X, Y)
        if a == 1:
            p = extend(q, X*T, Z)
            r = extend(q, min(b, X+z)*T, Z)
        else:
            p = extend(q, X*T, A-a*T)
            r = extend(q, min(b, X+z)*T, A-min(ONE, a+z)*T)
        assert tv(p, r) <= 2*T*z
        assert es(x, K, p, -T)-es(x, M, r, -T) == value
        assert (value <= 0) == (q >= qmin and z >= portion(a, b))
        return value

    grid = sorted({Z, 2*T, qmin, 2*(A-T), qmid, 2*A, F(1, 2), ONE})
    qtests = set(grid) | {(a+b)/2 for a, b in zip(grid, grid[1:])}
    n = 0
    for q in sorted(qtests):
        a, b = min(ONE, max(Z, (A-q/2)/T)), min(ONE, (q/2)/T)
        zstar = portion(a, b)
        critical = {Z, ONE, b, ONE-a, 2*ONE}
        critical.update(z for z in (zstar-F(1, 10**10), zstar, zstar+F(1, 10**10)) if z >= 0)
        for z in critical:
            verify(q, z)
            n += 1
        if q >= qmin:
            assert verify(q, zstar) == 0
            assert (zstar*2*T == threshold) == (q >= 2*A)
    print("q and TV checks", n)

    q = F(9, 500) if family == "separated" else F(21, 100)
    if family == "separated":
        p, r = extend(q, Z, Z), extend(q, q/2, Z)
    else:
        p, r = extend(q, Z, q/2), extend(q, q/2, Z)
    vg = var(K, p, -T, 1)-var(M, r, -T, 1)
    eg = es(x, K, p, -T)-es(x, M, r, -T)
    print("B", family, "q", q, "TV", tv(p, r), "VaR gap", vg, "ES gap", eg)
    assert vg*eg < 0


for name in base["FAMILIES"]:
    for calendar in ("A", "C"):
        check_other(calendar, name)
    check_B(name)
print("PASS global bounds, boundary probes and opposing risk signs")
