"""Exact T2 checks for shared and unmatched mode-mask couplings.

Usage: python -I -B coupling.py SOL
SOL is a clean copy of b128e145b3b15314a91aa1e424b58bc69bde0749.
This uses archived development books only. No trades, calibration or simulation.
"""
import csv
from fractions import Fraction as Q
from hashlib import sha256
import io
from itertools import product
from pathlib import Path
import sys

if not __debug__:
    raise SystemExit("Run without -O")

PIN = "d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36"
T = Q(1, 100)
A = Q(1, 9)
W = (A, 4*A, 4*A)
CAL = ("2017-03-31", "2018-04-30", "2020-12-31")
FAMILIES = {"series": ("base", "pair_12", "pair_34"),
            "separated": ("base", "pair_13", "pair_24")}
K, M = "kelly", "markowitz"


def read(root):
    b = (root / "research/algorithm_growth/m05_t2_r12/evidence/t2_status.csv").read_bytes()
    assert sha256(b).hexdigest() == PIN
    rows, aliases = {}, {}
    for r in csv.DictReader(io.StringIO(b.decode("utf-8"))):
        day, j, name, mask = r["key"].split("/")
        i = int(j)
        assert [day, j, name, mask] == [r[f] for f in ("calendar_origin", "regime", "method", "mask")]
        assert r["status"] == "PASS" and Q(r["regime_weight"]) == W[i]
        h = r["trace_sha256"]
        assert h == r["trace_seen_sha256"]
        v, e, unpaid = map(Q, (r["nav_usd"], r["equity_usd"], r["R_usd"]))
        assert v == Q(r["settled_cash_usd"]) + Q(r["unsettled_sales_usd"]) + unpaid + e
        assert Q(r["loss_after_writeoff_usd"]) == 100000-v + Q(26, 125)*e + unpaid
        assert unpaid >= 0 and aliases.setdefault(h, (v, e, unpaid, name)) == (v, e, unpaid, name)
        key = ("ABC"[CAL.index(day)], i, name, mask)
        assert key not in rows
        rows[key] = (100000 - v + e/5, 4*e/5, unpaid)
    assert len(rows) == 90 and len(aliases) == 85
    return rows


def usd(x):
    v = abs(x)*10**6
    assert v.denominator == 1
    return ("-" if x < 0 else "") + "%d.%06d" % divmod(v.numerator, 10**6)


def marginals(q):
    return (1-q, q/2, q/2)


def validate(p, q):
    assert all(x >= 0 for row in p for x in row)
    assert tuple(map(sum, p)) == W
    assert tuple(map(sum, zip(*p))) == marginals(q)


def concentrate(j):
    # q=1/2. All mode zero goes to column j. Mode 1 avoids column 1.
    row = tuple(A*int(i == j) for i in range(3))
    rem = tuple(v - x for v, x in zip(marginals(Q(1, 2)), row))
    a = min(rem[0], W[1])
    row1 = (a, Q(0), W[1]-a)
    p = (row, row1, tuple(x-y for x, y in zip(rem, row1)))
    validate(p, Q(1, 2))
    return p


def groups(rows, day, family):
    masks = FAMILIES[family]

    def x(name, i, j, delta, write):
        a, b, r = rows[day, i, name, masks[j]]
        return a + b*delta + write*r

    def var(name, p, delta, write):
        atoms = [(x(name, i, j, delta, write), p[i][j]) for i, j in product(range(3), repeat=2)]
        return min(v for v, _ in atoms if sum(z for w, z in atoms if w <= v) >= 1-T)

    return x, var


def certify(rows, day, family):
    x, var = groups(rows, day, family)
    # Mode 0 has mass >1%. K's VaR is at a mode-0 loss, strictly
    # above all other K losses. M's VaR need not be at a mode-0 loss.
    ext = list(product(range(3), (1, 2), range(3), (-T, T)))
    split = min(x(K, 0, i, d, 0)-x(K, r, j, d, 1) for i, r, j, d in ext)
    cross = min(x(K, 0, i, d, 0)-x(M, r, j, d, 1) for i, r, j, d in ext)
    out_m = min(x(M, 0, i, d, 0)-x(M, r, j, d, 1) for i, r, j, d in ext)
    lo, jl, dl = min((x(K, 0, j, d, 0)-x(M, 0, j, d, 1), j, d)
                     for j, d in product(range(3), (-T, T)))
    hi, jh, dh = max((x(K, 0, j, d, 1)-x(M, 0, j, d, 0), j, d)
                     for j, d in product(range(3), (-T, T)))
    assert A > T and split > 0 and cross >= lo > 0
    # For common mode-0 masses, P(M>VaR(K)-lo) <= P(K>VaR(K)) <= 1%.
    # P(M>=VaR(K)-hi) >= P(K>=VaR(K)) > 1%, as no outside K enters this tail.
    for a, j, d, wk, wm in ((lo, jl, dl, 0, 1), (hi, jh, dh, 1, 0)):
        p = concentrate(j)
        assert var(K, p, d, wk) - var(M, p, d, wm) == a
        assert var(K, p, d, 1) - var(M, p, d, 1) == a
    # For different couplings, classify all negative mode-0 mask pairs.
    signs = set()
    unmatched = []
    for i, j in product(range(3), repeat=2):
        a = min(x(K, 0, i, d, 0)-x(M, 0, j, d, 1) for d in (-T, T))
        b = max(x(K, 0, i, d, 1)-x(M, 0, j, d, 0) for d in (-T, T))
        assert a > 0 or b < 0
        if b < 0:
            signs.add((i, j))
        unmatched.append(a)
    expected = {(1, 2)} if family == "series" else {(0, 2), (1, 2)}
    assert signs == (expected if day == "B" else set())
    if day == "B":
        assert out_m > 0
        for d, name in product((-T, T), (K, M)):
            assert x(name, 0, 2, d, 0) > x(name, 0, 0, d, 1)
            assert x(name, 0, 0, d, 0) > x(name, 0, 1, d, 1)
    if day == "C" and family == "series":
        assert out_m == Q("-99.362576")
    print(day, family, "min", usd(lo), "max", usd(hi), "K0-Mout", usd(cross),
          "M0-Mout", usd(out_m), "unmatched min", usd(min(unmatched)))
    return lo, hi, min(unmatched)


def cycle(p, source, amount):
    a = [list(row) for row in p]
    a[0][source] -= amount
    a[0][2] += amount
    a[1][source] += amount
    a[1][2] -= amount
    assert sum(abs(x-y) for u, v in zip(a, p) for x, y in zip(u, v)) == 4*amount
    return a


def split_laws(rows):
    x, var = groups(rows, "B", "separated")
    q = Q(9, 50)
    p = [[r*z for z in marginals(q)] for r in W]
    validate(p, q)
    assert p[0][2] == T and p[0][0] > T and p[1][2] == Q("0.04")
    for d, ref in [(-T, "-402.562899"), (0, "-374.983699"), (T, "-347.404499")]:
        vk = var(K, p, d, 1)
        vm = var(M, p, d, 1)
        assert vk == x(K, 0, 0, d, 1) and vm == x(M, 0, 0, d, 1)
        # Any 0<eps<=1/25 raises the unique worst M mass strictly above 1%.
        for e in (Q(1, 25), Q(1, 10**12), Q(1, 10**60)):
            alt = cycle(p, 0, e)
            validate(alt, q)
            alt_v = var(M, alt, d, 1)
            alt_k = var(K, alt, d, 1)
            assert alt_v == x(M, 0, 2, d, 1) and alt_k == x(K, 0, 2, d, 1)
            assert vk - alt_v == Q(ref) and alt_k > alt_v and vk > vm
        print("B separated cycle", d, usd(vk-vm), usd(vk-alt_v), usd(alt_k-alt_v))
    # With unequal couplings B series fails iff pK(0,12)>=A-T and pM(0,34)>T.
    # B separated fails iff pK(0,24)<=T and pM(0,24)>T. The column cutoffs
    # are necessary and the following constructions also work for arbitrary q above them.
    for fam, qmin in (("series", 2*(A-T)), ("separated", 2*T)):
        _, quant = groups(rows, "B", fam)
        for q in (qmin + (Q(0) if fam == "series" else Q(1, 10**12)), Q(1, 2), Q(1)):
            rem = A - T
            if fam == "series":
                r0 = (Q(0), rem, T)
            else:
                r0 = (rem-min(rem, q/2), min(rem, q/2), T)
            r1 = [(a-b)/2 for a, b in zip(marginals(q), r0)]
            k = [r0, r1, r1]
            validate(k, q)
            for e in (min(r1[2], r0[1])/2, Q(1, 10**60)):
                assert 0 < e <= min(r1[2], r0[1])
                m = cycle(k, 1, e)
                validate(m, q)
                assert quant(K, k, 0, 1)-quant(M, m, 0, 1) < 0
                if fam == "separated" and q == Q(1, 2):
                    assert quant(K, k, -T, 1)-quant(M, m, -T, 1) == Q("-936.551925")
        print("B", fam, "q lower bound", qmin, "included" if fam == "series" else "excluded")
    assert var(K, concentrate(1), -T, 1)-var(M, concentrate(2), -T, 1) == Q("-936.551925")


if __name__ == "__main__":
    data = read(Path(sys.argv[1]))
    checks = [certify(data, d, f) for d, f in product("ABC", FAMILIES)]
    assert min(t[0] for t in checks) == Q("363.688889")
    assert max(t[1] for t in checks) == Q("3563.260048")
    assert min(t[2] for t in checks) == Q("-936.551925")
    split_laws(data)
    print("PASS T2 common marginals and coupling checks")
