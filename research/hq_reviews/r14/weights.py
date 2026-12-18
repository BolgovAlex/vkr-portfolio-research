"""Bounds for one common reweighting of the three M04 paths, with no new trades.
python -I -B weights.py BASE HQ13
"""
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
import csv
import io
import json
import sys

if not __debug__:
    raise RuntimeError("Run without -O")


def verified(path, digest):
    b = path.read_bytes()
    if sha256(b).hexdigest() != digest:
        raise ValueError(path)
    return b


def growth(x, y):
    """Enclose 10^4 ln(x/y) by the odd-power series on (-1, 1)."""
    assert x>0 and y>0
    z = (x-y)/(x+y)
    k = 8
    v = 20000*sum(z**j/j for j in range(1,2*k,2))
    t = 20000*abs(z)**(2*k+1)/((2*k+1)*(1-z*z))
    return v-t, v+t


def expectation(p, g):
    return sum(a*b for a,b in zip(p,g,strict=True))


def risk(p, loss):
    """VaR=lower quantile. ES=fractional mean of the worst 1%."""
    assert min(p)>=0 and sum(p)==1
    mass, tail = 0,0
    for level, weight in sorted(zip(loss,p),reverse=True):
        tail += min(weight,e-mass)*level
        mass += weight
        if mass>e:
            return level,tail/e
    raise AssertionError("probabilities")


def diff(p):
    return tuple(i-j for i,j in zip(risk(p,k),risk(p,a)))


def tv(p):
    return sum(abs(x-y) for x,y in zip(p,w))/2


def show(name, *numbers):
    print(name, *(format(float(z), ".12f") for z in numbers))


def narrow(tag, low, high):
    assert low<=high and high-low<Q(1,10**38)
    assert round(low,12) == round(high,12)
    show(tag,(low+high)/2)


base,hq = map(Path,sys.argv[1:])
root = base/"research/mop_dynamic_policy/reachable_guard_allocation_control"
verified(root/"PROTOCOL.md","f1ecfdab7000833ee65cc65cb6f9bbc0ff984be08f6d04e83498fd9265c5bb18")
raw = verified(root/"result.json","ecc8986166b4a8b723c867c749f67f1dc7979851f442fab6e5fba1c55dd1b5ad")
rows = verified(hq/"research/hq_reviews/r11/monthly_effects.csv",
                "4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac")
x = json.loads(raw)
paths = ["0","1","2","2021"]
rows = list(csv.DictReader(io.StringIO(rows.decode("ascii"))))
assert len(rows)==48
e = Q(1,100)
w = (Q(1,9),Q(4,9),Q(4,9))
assert x["setup"]["market_weights"]=={str(i):str(v) for i,v in enumerate(w)}
assert Q(x["setup"]["target"])==Q(1,20)
nav = {}
flags = ("holding_limit_breach","selected_moment_breach","selected_monthly_probability_breach")
for role, alias in [("kelly","B"),("equal","equal")]:
    counts = 0
    for name in paths:
        book = x[role]["market_paths"][name] if name!="2021" else x[role]["calendar_2021"]
        batch = [r for r in rows if r["path"]==name]
        assert len(batch)==book["book"]["decisions"]==len(book["signals"])==12
        balance = Q(100000)
        assert [d["start"] for d in batch] == sorted(book["signals"])
        for j,r in enumerate(batch):
            assert Q(r[alias+"_start_usd"])==balance
            assert not j or batch[j-1]["end"]==r["start"]
            balance = Q(r[alias+"_end_usd"])
            for field in flags:
                assert book["signals"][r["start"]][field] is False
                counts += 1
        assert balance == Q(book["book"]["accounting"]["terminal_nav_usd"])
        assert book["book"]["accounting"]["independent_daily_nav_marks"]==253
        nav[role,name] = balance
    assert counts==144
    print(role,"flags",counts,"breaches 0")

# Dependence on probabilities is linear for growth and piecewise linear for ES.
g = [growth(nav["kelly",i],nav["equal",i]) for i in paths]
lo,hi = tuple(zip(*g[:3]))
assert hi[2]<lo[0]<=hi[0]<0<lo[1] and g[3][0]>0
k,a = [[100000-nav[role,i] for i in paths[:3]] for role in ("kelly","equal")]
assert k[0]>k[1]>k[2] and a[0]>a[1]>a[2]
d0,d1,d2 = [x-y for x,y in zip(k,a)]
assert d0>0>d1 and d2>0
for role,loss in (("kelly",k),("equal",a)):
    prev = x[role]["market_tails"]["var_es"]["99/100"]
    assert risk(w,loss)==(Q(prev["var_usd"]),Q(prev["es_usd"]))
assert diff(w)==(d0,d0) and expectation(w,hi)<0
assert x["kelly_no_additional_risk_breach"] and x["kelly_positive_2021"]
assert not any(x[j] for j in ("kelly_passes_frozen_criterion","kelly_positive_M04","kelly_no_increase_in_es99"))
show("path growth bp",*lo,g[3][0])
show("loss gaps USD",d0,d1,d2)
show("M04 growth bp",expectation(w,lo))
# Equality for growth alone: move mass from path 2 to path 1.
min_g = -expectation(w,hi)/(hi[1]-lo[2])
max_g = -expectation(w,lo)/(lo[1]-hi[2])
assert 0<min_g<=max_g<w[2]
narrow("TV growth equality",min_g,max_g)
# Even 1% probability on path 1 is insufficient for positive growth.
assert (1-e)*hi[0]+e*hi[1] < 0
# Thus all candidates passing growth have p1>e. For p0<=e the ES gap
# equals (p0*d0 + (e-p0)*d1)/e. If p0>e both gaps are d0.
cap = -e*d1/(d0-d1)
rad = w[0]-cap
assert 0<cap<e<w[0] and max_g<w[0]-e<rad
qvar = (e,w[1]+w[0]-e,w[2])
qes = (cap,w[1]+rad,w[2])
assert diff(qvar)==(d1,d0) and diff(qes)==(d1,0)
assert tv(qvar)==w[0]-e and tv(qes)==rad
assert expectation(qes,lo)>0 and expectation(qvar,lo)>0
print("p0 ceiling, TV VaR, TV joint",cap,w[0]-e,rad)
show("p0 ceiling, TV VaR, TV joint",cap,w[0]-e,rad)
show("witness probabilities",*qes)
show("witness growth bp and ES gap USD",expectation(qes,lo),diff(qes)[1])
# All closest solutions remove exactly rad from p0 and add nonnegative
# amounts to paths 1 and 2. Positive growth imposes a strict lower cut.
z = (cap,w[1],w[2]+rad)
left = -expectation(z,hi)/(hi[1]-lo[2])
right = -expectation(z,lo)/(lo[1]-hi[2])
assert 0<left<=right<rad
narrow("strict cut on increment of p1",left,right)
for delta in (-Q(1,10**16),0,Q(1,10**16)):
    p = (cap+delta,w[1]+rad-delta,w[2])
    assert expectation(p,lo)>0 and (diff(p)[1]<=0)==(delta<=0)
    p = (e+delta,qvar[1]-delta,w[2])
    assert (diff(p)[0]<=0)==(delta<=0) and diff(p)[1]>0
print("PASS: fixed baseline still fails. TV is a sensitivity, not a selection rule.")
