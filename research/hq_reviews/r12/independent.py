"""U4, exact inequalities for minimal heavy and maximal light subsets.

Run python -B independent.py BASE U3 T1. The adjacent sign_probe.py is
checked for identity only. None of its functions or outputs is used here.
"""
from fractions import Fraction as F
from pathlib import Path
from hashlib import sha256, sha1
from itertools import product
import csv
import gzip
import io
import json
import sys

if not __debug__:
    raise RuntimeError("Run without -O")
if len(sys.argv) != 4:
    raise SystemExit("usage: python -B independent.py BASE U3 T1")

BASE, U3, T1 = map(Path, sys.argv[1:])
HERE = Path(__file__).resolve().parent


def read(p, pin):
    b = p.read_bytes()
    assert sha256(b).hexdigest() == pin, p
    return b


read(HERE / "sign_probe.py", "28ec9e98d69ba1a676416edd7cd5f679af02ee0ceaa1bb276e3c6352c7ac5bb2")
meta = json.loads(
    read(
        U3 / "M05_U3/inputs.json",
        "b286bea32fb47196a84be9c80ddb4ecbe02a5b3e7742d8edc8a047dee91f6c1e",
    )
)


def file(path):
    (a,) = [e for e in meta if e["path"].endswith(path)]
    where = {
        "f434111fe22c259a61ba0f2f3e01042a452af96c": BASE,
        "71870ae072f8fef4ba9203a6400d6c0b6693902b": T1,
        "d19fc5ac9bfb121df86186a9f8f06ae9e5bc984c": U3,
    }[a["revision"]]
    b = read(where / a["path"], a["sha256"])
    assert sha1(b"blob %d\0" % len(b) + b).hexdigest() == a["blob"]
    return b


groups = json.loads(gzip.decompress(file("annual_joint_caps/transfer/paths.json.gz")))
groups["2020-12-31"] = json.loads(gzip.decompress(file("annual_joint_caps/paths.json.gz")))
families = json.loads(file("annual_joint_caps/protocol.json"))["families"]
fixed = json.loads(file("evidence/results.json"))["results"]
receipts = json.loads(file("evidence/independent-review.json"))["books"]
assert all(
    a["trace_sha256"] == receipts[a["book"]]["trace_sha256"]
    and F(a["dividend_receivables_usd"]) == F(receipts[a["book"]]["rights"]) == 0
    for a in fixed
)
base = {a["trace_sha256"] for a in fixed}
table = {
    r["key"]: r for r in csv.DictReader(io.StringIO(file("M05_U2/classification.csv").decode()))
}
X = {}
aliases = {}
for calendar, day in zip("ABC", sorted(groups)):
    for r in groups[day]:
        mode = r["mode"]
        assert F(r["market"]["weight"]) == F((1, 4, 4)[mode], 9)
        for m in ("kelly", "markowitz"):
            for mask, a in r["results"]["conservative/" + m + "/20"].items():
                k = f"{day}/{mode}/{m}/{mask}"
                h = a["trace_sha256"]
                loss = 100000 - F(a["nav_usd"])
                equity = F(a["retained_equity_usd"])
                row = table[k]
                assert h == row["trace_sha256"] and F(row["L"]) == loss and F(row["E"]) == equity
                assert aliases.setdefault(h, (loss, equity, m)) == (loss, equity, m)
                X[calendar, m, mode, mask] = (loss + equity / 5, 4 * equity / 5, h)
assert (
    len(X) == len(table) == 90 and len(aliases) == 85 and len(base) == 3 and base <= aliases.keys()
)
lim = F(1, 100)
D = F("2303.957476")
I = set(range(9))
# 18 times mass in each atom at q=0 and q=1
c0 = [2, 8, 8, 0, 0, 0, 0, 0, 0]
c1 = [0, 0, 0, 1, 4, 4, 1, 4, 4]


def restrict(S, a, b, strict):
    """Keep values of x with a+b*x >= 0 (strictly positive for an open bound)."""
    if S is None:
        return
    l, r, lo, ro = S
    if b == 0:
        return S if a > 0 or a == 0 and not strict else None
    z = -a / b
    if b > 0:
        if z > l:
            l, lo = z, strict
        elif z == l:
            lo |= strict
    else:
        if z < r:
            r, ro = z, strict
        elif z == r:
            ro |= strict
    if l < r or (l == r and not (lo or ro)):
        return l, r, lo, ro


def domains(S, T, heavy):
    plus = 1 if heavy else -1
    a = sum(c0[i] for i in T)
    b = sum(c1[i] for i in T)
    return restrict(S, plus * (a - 18 * lim), F(plus * (b - a)), heavy)


def minimal(S, U, heavy):
    """For heavy U every deletion must be light. For light U every addition must be heavy."""
    S = domains(S, U, heavy)
    for i in U if heavy else I - U:
        S = domains(S, U ^ {i}, not heavy)
    return S


sets = [{i for i in I if bits >> i & 1} for bits in range(512)]
# All minimal heavy U and complements of maximal light V overlapping in q.
tests = []
for U in sets:
    zone = minimal((0, 1, False, False), U, True)
    if zone:
        for V in sets:
            if S := minimal(zone, V, False):
                tests.append((U, I - V, S))
print("q-feasible minimal heavy/maximal light pairs", len(tests))


def h(c, m):
    return X[c, "markowitz", 0, "base" if m == "b" else "pair_" + m][2]


single = {
    (c, p): F(y)
    for c, items in (
        (
            "A",
            dict(
                zip(
                    ("b", "12", "13", "24", "34"),
                    ("2077.414896", "1845.052312", "1937.626481", "1422.167432", "2196.063017"),
                )
            ),
        ),
        ("B", {"b": "1577.785732", "13": "1819.987285", "34": "1247.653981"}),
        ("C", {"12": "446.996913"}),
    )
    for p, y in items.items()
}
joint = {("B", "12"): F("2256.036189"), ("B", "34"): F("543.278966")}
allcontrols = set(h(*k) for k in single.keys() | joint.keys())
assert len(allcontrols) == 10 and not base.intersection(allcontrols)


def lines(c, f, m):
    return [X[c, m, i, mask] for mask in ("base", *families[f]) for i in range(3)]


count = 0
for alt, val in joint.items():
    strict = {h(*k): v for k, v in (single | {alt: val}).items()}
    for day, fam in product("ABC", families):
        K = lines(day, fam, "kelly")
        M = lines(day, fam, "markowitz")
        for U, W, qdomain in tests:
            # Failure iff some common d gives M_i >= K_j for all i in U, j outside V.
            # Supremum at an open upper bound must strictly exceed every K_j.
            # Unchecked equal hashes have the same residual even across masks.
            S = (-lim, lim, False, False)
            for i, j in product(U, W):
                a, b, m = M[i]
                g, v, _ = K[j]
                high = 0 if m in base else strict.get(m, D)
                S = restrict(S, a + high - g, b - v, m in strict)
                if S is None:
                    break
            assert S is None, (alt, day, fam, qdomain, S, U, W)
            count += 1
print("all possible Delta<=0 regions infeasible in both open boxes", count)


def gap(day, fam, q, u):
    p = [(x * (1 - q) + y * q) / 18 for x, y in zip(c0, c1)]

    def var(m):
        lines_m = lines(day, fam, m)
        values = [a - b * lim + u.get(code, 0) for a, b, code in lines_m]
        return min(t for t in values if sum(w for x, w in zip(values, p) if x <= t) >= 1 - lim)

    return var("kelly") - var("markowitz")


# Only the necessity witnesses use a grid of q, to find one equality for
# each excluded boundary. Sufficiency above works on whole intervals.
for cons in [{k: v} for k, v in single.items()] + [joint]:
    day = next(iter(cons))[0]
    witness = next(
        (fam, F(i, 100))
        for fam, i in product(families, range(101))
        if gap(day, fam, F(i, 100), {h(*k): v for k, v in cons.items()}) == 0
    )
    print("equality", cons, witness)
for a, b, r in [
    (D, 0, "543.278966"),
    (0, F("1247.653980"), "1577.785732"),
    (D, F("1247.653980"), "-47.921287"),
    (F("2256.036189"), F("543.278966"), "0"),
]:
    z = gap("B", "series", F(27, 200), {h("B", "12"): a, h("B", "34"): b})
    assert z == F(r)
    print("B", a, b, z)
