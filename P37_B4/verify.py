"""Exact P37-B4 regression tests. All numbers are synthetic."""
from collections import Counter
from fractions import Fraction as Q
from hashlib import sha256
from itertools import combinations_with_replacement, product
from pathlib import Path
from statistics import variance
import json

from certificate import EPS, certify, masked, score_bounds

if not __debug__:
    raise RuntimeError("Run without -O")

ROOT = Path(__file__).resolve().parents[1]


def verify_inputs():
    manifest = json.loads((ROOT / "P37_B4/inputs.json").read_bytes())
    for item in manifest["inputs"]:
        if item["path"].startswith(("P37_B2/", "P37_B3/")):
            b = (ROOT / item["path"]).read_bytes()
            assert item["sha256"] in {sha256(s).hexdigest() for s in (b, b.replace(b"\r\n",b"\n"))}


def select(keys, scores, e):
    """Literal J1 point rule. None signals fallback, not an ordinary row."""
    admitted = [i for i,d in enumerate(scores) if d > e]
    if not admitted:
        return None
    highest = max(scores[i] for i in admitted)
    return min((i for i in admitted if highest-scores[i] <= e), key=keys.__getitem__)


def inspect(rows, e=EPS):
    keys = [r[0] for r in rows]
    low = [r[1] for r in rows]
    answer = certify(rows, complete=True, e=e)
    assert answer.lower == select(keys,low,e)
    if not answer.stable:
        i = answer.lift
        assert rows[i][1] < rows[i][2]
        low[i] = rows[i][2]
        assert answer.lower != select(keys,low,e)
    return answer


def boxes():
    # Dimensionless integer units e. Same enumeration as the external direct oracle.
    axes = tuple(combinations_with_replacement((-1,1,2,3,4),2))
    codes, stats = bytearray(), Counter()
    for n in range(5):
        for intervals in product(axes,repeat=n):
            rows = tuple((i,a,b) for i,(a,b) in enumerate(intervals))
            out = inspect(rows,1)
            stats[out.reason] += 1
            codes.append(255 if not out.stable else 0 if out.lower is None else out.lower+1)
    digest = sha256(codes).hexdigest()
    assert len(codes) == 54241
    print("boxes", len(codes), dict(stats), "all lifts checked", codes.count(255))
    print("classification sha256", digest)
    return digest


def edges():
    e = EPS
    # Row 0 has higher priority in each pair.
    for bounds, why in [
        ([], "always_S"), ([(e,e)], "always_S"), ([(e,2*e)], "admission"),
        ([(e,e),(2*e,2*e)],"always_w"), ([(2*e,2*e)]*2,"always_w"),
        ([(2*e,2*e),(2*e,3*e)],"always_w"),
        ([(2*e,2*e),(2*e,3*e+e/3)],"band"),
        ([(0,2*e),(3*e,3*e)],"priority"),
        ([(0,2*e-e/3),(3*e,3*e)],"always_w"),
        ([(3*e,10*e),(3*e,10*e)],"band"),
        ([(3*e,10*e),(3*e,4*e)],"always_w")]:
        out = inspect([(i,*v) for i,v in enumerate(bounds)])
        assert out.reason == why
        print("bounds in e",[(str(a/e),str(b/e)) for a,b in bounds],out)
    # Global, non-transitive tie band. Check each key and the original list order.
    assert select([0,1,2],[2*e,3*e,4*e],e) == 1
    for keys in [[(-300,300,(0,)),(-301,310,(1,))],
                 [(-300,310,(0,)),(-300,300,(1,))],
                 [(-300,300,(1,)),(-300,300,(0,))]]:
        assert inspect([(k,2*e,2*e) for k in keys]).lower == 1
    for rows,full in [([],False),([(0,2,1)],True),([(0,0,1e-9)],True)]:
        try:
            certify(rows,complete=full)
        except ValueError:
            continue
        raise AssertionError("invalid input was certified")
    print("priority T, R, lots, global band, incomplete/invalid input OK")


def masks():
    n = 0
    axes = tuple(combinations_with_replacement((-2,0,1,3),2))
    for bounds in product(axes, repeat=3):
        delta = (1,-2,3)
        scores = []
        for v in product(*bounds):
            d = tuple(u*k for u,k in zip(v,delta))
            scores.append(min([sum(d)] + [sum(d[:i]+d[i+1:]) for i in range(len(d))]))
        assert score_bounds(delta,bounds) == (min(scores),max(scores))
        n += 1
    assert masked((-3,0,-1)) == (-4,None) and masked((3,3,-1)) == (2,0)
    # Perfectly opposed contributions: the upper endpoint is reached in the interior.
    assert score_bounds([1,1],[(0,1)]*2) == (0,1)
    assert [masked((t,1-t))[0] for t in (0,Q(1,2),1)] == [0,Q(1,2),0]
    print("signed intervals",n,"tie mask, empty mask, internal maximum OK")


def shared():
    ids, K = "CDZAB", Q("1.0003")
    candidates = list(product((0,1), repeat=5))
    mark = lambda v: 100*sum(v)
    ref = max((v for v in candidates if mark(v)<=375),key=lambda v:(mark(v),v))
    lots = {"".join(i for i,k in zip(ids,v) if k):v for v in candidates
            if 294 <= mark(v) <= 300 and 105*K*sum(v)<=100000
            and all(abs(mark(v[s])-mark(ref[s]))<=6 for s in (slice(2),slice(2,5)))}
    assert set(lots) == {"CDZ","CDA","CDB"} and ref == lots["CDZ"]
    assert {(mark(v),105*K*sum(v)) for v in lots.values()} == {(300,Q("315.0945"))}
    names = ("CDA","CDB")
    keys = [(-300,105*K*3,lots[q]) for q in names]
    assert keys[1] < keys[0]
    varying = ((0,0),(0,0),(-2,-Q(1,2)),(1,1),(Q(3,2),Q(3,2)))
    delta = [tuple(a-b for a,b in zip(lots[q],ref)) for q in names]
    rows = [(k,*score_bounds(d,varying)) for k,d in zip(keys,delta)]
    answer = inspect(rows)
    assert (answer.lower,answer.lift,answer.reason) == (1,0,"band")
    radii = (0,0,9,3,5)
    for n in range(500,2001):
        x = Q(n,1000)
        v = (0,0,-x,1,Q(3,2))
        path = [tuple(100*K+y+s*r for y,r in zip(v,radii)) for s in (-1,1)]
        risk = [variance([sum(a*y for a,y in zip(lots[q],p))/300-1 for p in path])
                for q in ("CDZ",*names)]
        assert risk == [Q(9,5000),Q(1,5000),Q(1,1800)]
        assert min(risk[0]-r for r in risk[1:]) > Q("1e-15")
        winners = []
        for d in delta:
            gains = [sum(sum(a*(y-100*K) for i,(a,y) in enumerate(zip(d,p)) if i!=m)
                         for p in path)/2 for m in (-1,0,1,2,3,4)]
            winners.append((min(gains),gains.index(min(gains))-1))
        assert winners == [(min(x,1),3 if x<1 else 2),(min(x,Q(3,2)),4 if x<Q(3,2) else 2)]
        assert select(keys,[d for d,_ in winners],EPS) == 1
        if n in (500,1000,1500,2000):
            print("shared x",x,*[str(d)+"@"+ids[i] for d,i in winners],"CDB")
    print("shared 1501 probes: constant CDB, product unresolved; impossible lift (1,1/2)")


if __name__ == "__main__":
    verify_inputs()
    edges()
    masks()
    shared()
    digest = boxes()
    from direct import run
    assert digest == run()["sha256"]
    print("direct classifications agree, P37-B4 OK")
