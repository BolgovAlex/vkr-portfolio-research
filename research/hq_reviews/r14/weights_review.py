"""Independent S09-W1 certificate. Python 3.10+ standard library.
python -I -B weights_review.py BASE HQ13
"""
from fractions import Fraction as Q
from decimal import Decimal
import csv, hashlib, io, json, sys
from pathlib import Path
from itertools import product

if not __debug__:
    raise RuntimeError("Run without -O")

def pin(file, sha, git):
    b = file.read_bytes()
    assert hashlib.sha256(b).hexdigest() == sha
    assert hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest() == git
    return b

base,hq = map(Path,sys.argv[1:])
folder = base / "research/mop_dynamic_policy/reachable_guard_allocation_control"
pin(folder / "PROTOCOL.md","f1ecfdab7000833ee65cc65cb6f9bbc0ff984be08f6d04e83498fd9265c5bb18","9aff213de8b30a5e5a4590a1c698c4649e10c327")
raw = pin(folder / "result.json","ecc8986166b4a8b723c867c749f67f1dc7979851f442fab6e5fba1c55dd1b5ad","e1dbabf6a193644a1f305b010b2fc68453807312")
table = pin(hq / "research/hq_reviews/r11/monthly_effects.csv","4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac","bb6a72ae9da7fdc7e7608dc18d70a15f59953d2b")
j = json.loads(raw,parse_float=Q)
rows = list(csv.DictReader(io.StringIO(table.decode("ascii"))))
eps, initial = Q(1,100), (Q(1,9),Q(4,9),Q(4,9))
assert len(rows)==48 and Q(j["setup"]["target"])==Q(1,20)
assert tuple(Q(j["setup"]["market_weights"][str(i)]) for i in range(3))==initial

def bounds(r):
    # 10^4 ln(r) via the atanh series and a geometric tail majorant.
    t = (r-1)/(r+1)
    assert abs(t)<Q(1,50)
    val = sum(20000*t**i/i for i in range(1,21,2))
    err = 20000*abs(t)**21/(21*(1-t*t))
    assert err<Q(1,10**30)
    return val-err,val+err

losses = [[],[]]
g = []
flags = 0
for path in ("0","1","2","2021"):
    seq = [r for r in rows if r["path"]==path]
    assert len(seq)==len(j["pairs"][path]["months"])==12
    endpoints = []
    for side,(policy,c) in enumerate((("kelly","B"),("equal","equal"))):
        a = j[policy]
        book = a["calendar_2021"] if path=="2021" else a["market_paths"][path]
        stats = book["book"]["accounting"]
        assert stats["independent_daily_nav_marks"]==253 and len(book["signals"])==12
        nav = Q(100000)
        for row,mon in zip(seq,j["pairs"][path]["months"]):
            assert (row["start"],row["end"])==(mon["start"],mon["end"])
            assert Q(row[c+"_start_usd"])==nav
            nav=Q(row[c+"_end_usd"])
            signal=book["signals"][row["start"]]
            for f in ("holding_limit_breach","selected_moment_breach","selected_monthly_probability_breach"):
                assert signal[f] is False and book["counts"][f]==0
                flags += 1
        assert nav==Q(stats["terminal_nav_usd"])
        endpoints.append(nav)
        losses[side].append(100000-nav)
    g.append(bounds(endpoints[0]/endpoints[1]))
assert flags==288 and g[3][0]>0
assert all(a>b>c for a,b,c,_ in losses)
assert g[2][1]<g[0][0]<g[0][1]<0<g[1][0]
assert (1-eps)*g[0][1]+eps*g[1][1]<0  # positive growth forces y>eps
d = [a-b for a,b in zip(*losses)]
assert d[2]>d[0]>0>d[1]
def tv(p):
    return sum(abs(a-b) for a,b in zip(initial,p))/2

def risk(L,p):
    c = total = Q()
    for val,weight in sorted(zip(L,p)):
        c += weight
        if c>=1-eps:
            v=val
            break
    return v, v+sum(w*max(l-v,0) for w,l in zip(p,L))/eps

def delta(x,y):
    p=x,y,1-x-y
    assert min(p)>=0
    k,m=[risk(L,p) for L in losses]
    return k[0]-m[0],k[1]-m[1]

def bracket(f):
    v=[f(*z) for z in product(*g[:3])]
    lo,hi=min(v),max(v)
    assert hi-lo<Q(1,10**27)
    return lo,hi

a = -eps*d[1]/(d[0]-d[1])
r = initial[0]-a
v = initial[0]-eps
upper = 1-initial[2]-a
lower = bracket(lambda g0,g1,g2: (-g2+(g2-g0)*a)/(g1-g2))
t = bracket(lambda g0,g1,g2: -(g0+4*g1+4*g2)/(9*(g1-g2)))
assert 0<t[0]<t[1]<v<r
assert initial[1]<lower[0]<lower[1]<upper
assert delta(a,upper)==(d[1],0) and tv((a,upper,initial[2]))==r
assert delta(eps,initial[1]+v)==(d[1],d[0])
assert delta(eps,0)==(d[2],d[0])
# Check the full risk inequalities against lower CDF quantiles.
N=0
for x in [Q(),a,eps,initial[0],Q(1),a-Q(1,10**18),a+Q(1,10**18),eps+Q(1,10**18)]:
    z=(eps*d[2]+(d[0]-d[2])*x)/(d[2]-d[1])
    for y in (Q(),eps-x,eps,1-x,z,z-Q(1,10**18),z+Q(1,10**18),upper):
        if 0<=y<=1-x:
            dv,de = delta(x,y)
            assert (dv<=0)==(x<=eps<x+y)
            assert (de<=0)==(x<=a and y>=z)
            N+=1
def fmt(x):
    return format(Decimal(x.numerator)/Decimal(x.denominator),".15f")
print("flags",flags,"boundary checks",N)
print("growth bp",*[fmt(m) for m,_ in g])
print("loss differences",*map(str,d))
print("growth tie TV",fmt(t[0]),"VaR minimum TV",v)
print("criterion minimum TV",r,fmt(r),"x",a,fmt(a))
print("all nearest y (left open, right closed)",fmt(lower[0]),fmt(upper))
print("right endpoint growth bp",fmt(bracket(lambda u,v,w:a*u+upper*v+initial[2]*w)[0]))
