"""Binary64 audit on synthetic scores only. The optional argument checks pinned A2."""
import ast
from fractions import Fraction as Q
from hashlib import sha256
from math import fsum, inf, isclose, nextafter, ulp
from pathlib import Path
import inspect
import sys

from certificate import EPS, certify, masked

if not __debug__:
    raise RuntimeError("Run without -O")

# Exact source excerpts from selection.py at 5b81cbbc4220a63685f2fdf659204b7782dbafa3.
MIN_GAIN = 1e-9


def worst_mask(contributions):
    """Индекс общей отмены или None, если худшая маска оставляет все покупки."""
    total = fsum(contributions)
    biggest = max(contributions, default=0.0)
    if biggest <= 0:
        return total, None
    return total - biggest, contributions.index(biggest)


def choose_winner(candidates):
    if not candidates:
        return None
    best_gap = max(row[0] for row in candidates)
    tied = (row for row in candidates if best_gap - row[0] <= MIN_GAIN)
    return min(tied, key=lambda row: (-row[1], row[2], row[3]))


F = Q.from_float
EF = F(MIN_GAIN)
A2 = "94f93309317b38836f91f6b1abba351109a7f3048722c6af1c7c7216dcd38243"


def check_source(path):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != A2:
        raise ValueError("Expected unmodified A2 Git blob")
    src = raw.decode("utf-8")
    nodes = ast.parse(src).body
    for func in (worst_mask, choose_winner):
        node, = (n for n in nodes if getattr(n,"name","") == func.__name__)
        assert ast.get_source_segment(src,node) == inspect.getsource(func).strip()
    assert "\nMIN_GAIN = 1e-9\n" in src and "if score > MIN_GAIN:" in src


def guard(true_rows, computed_rows):
    """Same ordered rows, complete and certified enclosures required.
    Each computed bound encloses final stored scores, AFTER every reduction.
    Assumes finite binary64, correct round-to-nearest and identical exact tie keys.
    None as input means no bound. None as certified winner denotes the S flag.
    """
    if true_rows is None or computed_rows is None:
        return "UNKNOWN"
    if [r[0] for r in true_rows] != [r[0] for r in computed_rows]:
        return "UNKNOWN"
    a = certify(true_rows, complete=True)
    b = certify(computed_rows, complete=True, e=EF)
    if a.stable and b.stable and a.lower == b.lower:
        return "S" if a.lower is None else a.lower
    return "UNKNOWN"


def singleton(scores):
    return [(i,x,x) for i,x in enumerate(scores)]


def machine(scores):
    # Synthetic equal T,R and strictly ordered lots.
    found = choose_winner([(score,300,315,(i,)) for i,score in enumerate(scores)
                           if score > MIN_GAIN])
    return None if found is None else found[3][0]


def audit_scores(label, exact, computed, expected):
    a, b = singleton(exact), singleton(tuple(map(F,computed)))
    left = certify(a,complete=True).lower
    right = machine(computed)
    assert (left,right) == expected
    assert certify(b,complete=True,e=EF).lower == right
    out = guard(a,b)
    assert out == ("UNKNOWN" if left != right else "S" if left is None else left)
    print(label,"exact",left,"binary64",right,"guard",out)


def decomposition(d, true):
    # Errors for this actual computation. No general fsum error bound assumed.
    store = tuple(map(F,d))
    val, _ = worst_mask(d)
    raw = F(fsum(d))
    removed = max(0,*store)
    errors = masked(store)[0]-true, raw-sum(store), F(val)-(raw-removed)
    assert sum(errors) == F(val)-true
    return val, errors


def b3():
    # Order CDB, CDA by key. Evaluate the affine B3 formulas in the stated order.
    for t,idx in ((Q(504399999,2120000000),0),(Q(535600001,2070000000),1)):
        exact = [Q(".5044")-Q("2.12")*t, Q("2.07")*t-Q(".5356")]
        assert exact[idx] == EPS and exact[1-idx] < 0
        u = float(t)
        z = 5.7356 + 4.28*u
        d = [0.5044-2.12*u, 2.07*u-0.5356]
        result = [decomposition((z,x),true) for x,true in zip(d,exact)]
        val,err = result[idx]
        assert d[idx] < MIN_GAIN < val
        assert isclose(val,d[idx],rel_tol=1e-13,abs_tol=1e-12)
        print("B3",t,"term",d[idx],"score",val,"input,sum,sub errors",*err)
        audit_scores("B3",exact,[r[0] for r in result],(None,idx))


def main():
    if len(sys.argv)>1:
        check_source(sys.argv[1])
    assert sys.float_info.radix == 2 and sys.float_info.mant_dig == 53
    assert EF > EPS and F(ulp(MIN_GAIN)) == Q(1,2**82)
    print("e",EPS,"binary threshold",EF,"excess",EF-EPS,"None = S")
    b3()
    audit_scores("threshold alone",[EF],[MIN_GAIN],(0,None))
    audit_scores("inclusive band",[3*EPS,4*EPS],[3e-9,4e-9],(0,1))
    y,x = 1.0000000000000005e-9,2.0000000000000005e-9
    assert F(x)-F(y) == EF == F(x-y)
    audit_scores("exact gap equals binary threshold",[F(y),F(x)],[y,x],(1,0))
    for base,direction,expected in [(1.,-inf,(None,0)),(32.,inf,(0,None))]:
        a = nextafter(MIN_GAIN,direction)
        val, errors = decomposition((base,a),F(a))
        assert not errors[0] and errors[1] and not errors[2]
        print("fsum",base,a,val,"error",errors[1])
        audit_scores("sum alone",[F(a)],[val],expected)
    peak = nextafter(2.**-31,0.)
    small = 6447604371278023 * 2.**-84
    d = (peak,small,small,small)
    exact = 3*F(small)
    val,errors = decomposition(d,exact)
    assert errors == (0,0,-Q(1,2**84)) and val == MIN_GAIN
    print("subtraction",val,"error",errors[2])
    audit_scores("subtraction alone",[exact],[val],(0,None))

    # Scores are > binary threshold. Check both directions of the inclusive band.
    h = ulp(MIN_GAIN)
    total = 0
    for i in range(1,101):
        a = MIN_GAIN+i*h
        for offset in range(-48,48):
            b = a+MIN_GAIN+offset*h
            assert (b-a<=MIN_GAIN) == (F(b)-F(a)<=EF)
            total += 1
    assert guard([(0,EPS,EPS+EPS/10)],[(0,EF,EF+EPS/10)]) == "UNKNOWN"
    assert guard([(0,2*EPS,3*EPS)],None) == "UNKNOWN"
    assert guard([(0,2*EPS,3*EPS)],[(0,EPS*3/2,4*EPS)]) == 0
    assert guard([(0,0,EPS/2)],[(0,0,EPS/2)]) == "S"
    print(total,"gap checks; insufficient precision UNKNOWN; safe winner and S OK")


if __name__ == "__main__":
    main()
