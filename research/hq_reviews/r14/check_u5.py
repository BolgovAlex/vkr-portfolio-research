"""M05-U5. Independent extremal and threshold certificates using T2 only.

python -I -B check_u5.py /.../evidence/t2_status.csv
"""
import csv
import hashlib
import io
from fractions import Fraction as Q
from itertools import combinations, permutations, product
from pathlib import Path
import sys

if not __debug__:
    raise RuntimeError('Run without -O')

e, r = Q(1, 100), Q(1, 9)
one_half = Q(1, 2)
raw = Path(sys.argv[1]).read_bytes()
assert hashlib.sha256(raw).hexdigest() == "d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36"
rows = list(csv.DictReader(io.StringIO(raw.decode("utf8"))))
assert len(rows) == 90 and len({x["trace_sha256"] for x in rows}) == 85
data = {}
for x in rows:
    key = (x["calendar_origin"], x["method"], x["mask"], int(x["regime"]))
    assert key not in data and x["status"] == "PASS"
    v, a, w, c, s, end = [Q(x[name+"_usd"]) for name in
        ("nav", "equity", "R", "settled_cash", "unsettled_sales", "loss_after_writeoff")]
    assert v == a+w+c+s and w >= 0 and end == 100000-v+Q(26, 125)*a+w
    data[key] = (100000-v+a/5, 4*a/5, w)


def atoms(cal, method, masks):
    return [data[cal, method, m, i] for i in range(3) for m in masks]


def loss(lines, d, full=True):
    return tuple(a+b*d+w*full for a,b,w in lines)


def marg(q):
    return 1-q, q/2, q/2


def matrix(q, x, order=None):
    rem = [c-z for c,z in zip(marg(q), x)]
    assert sum(x) == r and min(x) >= 0 and min(rem) >= 0
    y = [z/2 for z in rem]
    if order:
        # All six greedy allocations include every vertex of the
        # 2 x 3 residual transportation polytope.
        avail = 4*r
        for i in order:
            y[i] = min(rem[i], avail)
            avail -= y[i]
    assert sum(y) == 4*r
    return tuple(x)+tuple(y)+tuple(a-b for a,b in zip(rem,y))


def tv(p, p2):
    return sum(abs(x-y) for x,y in zip(p,p2))/2


def risks(losses, probs):
    assert min(probs) >= 0 and sum(probs) == 1
    mass, tail = 0, 0
    for z, p in sorted(zip(losses,probs), reverse=True):
        tail += z*min(p,e-mass)
        mass += p
        if mass > e:
            return z,tail/e
    raise AssertionError


def gap(k,m,p,s):
    return tuple(a-b for a,b in zip(risks(k,p),risks(m,s)))


def product_extrema(K,M):
    # For fixed q a finite-atom quantile is continuous in the losses
    # and piecewise affine in d. For fixed d, cross each prefix of the
    # ordered atoms with the strict 1% tail boundary.
    ds = {-e,e}
    for lines in K,M:
        for (u,b,w),(v,c,z) in combinations(lines,2):
            if b != c and -e <= (v+z-u-w)/(b-c) <= e:
                ds.add((v+z-u-w)/(b-c))
    def law(q):
        return [s*z for s in (r,4*r,4*r) for z in marg(q)]
    vals = []
    for d in ds:
        k,m = loss(K,d),loss(M,d)
        qs = {Q(0),Q(1)}
        for lines in k,m:
            a,b = 0,0
            for _,p,h in sorted(zip(lines,law(Q(0)),law(Q(1))), reverse=True):
                a,b = a+p,b+h
                if a != b and 0 <= (e-a)/(b-a) <= 1:
                    qs.add((e-a)/(b-a))
        ordered = sorted(qs)
        qs.update((a+b)/2 for a,b in zip(ordered,ordered[1:]))
        for q in qs:
            vals.append(gap(k,m,law(q),law(q))[0])
    return min(vals),max(vals)


def common(K,M):
    # Bounds are valid for partial write-offs. The three matched regime-0
    # gaps bound both quantile gaps, provided both separation checks pass.
    bottom, top, cross, unpaired = [],[],[],[]
    for d in -e,e:
        kl,ku = loss(K,d,False),loss(K,d)
        ml,mu = loss(M,d,False),loss(M,d)
        assert min(kl[:3]) > max(ku[3:])
        bottom.extend(a-b for a,b in zip(kl[:3],mu[:3]))
        top.extend(a-b for a,b in zip(ku[:3],ml[:3]))
        cross.append(min(kl[:3])-max(mu[3:]))
        unpaired.append(min(kl[:3])-max(mu))
    limits = min(bottom),max(top)
    assert min(cross) >= limits[0] > 0
    # Attainment by full write-off, all mass of row 0 in a single cell.
    ps = {matrix(one_half,x,perm) for x in permutations((r,0,0))
          for perm in permutations(range(3))}
    same, unequal = [],[]
    for d in -e,e:
        k,m = loss(K,d),loss(M,d)
        for p,s in product(ps,ps):
            ans = gap(k,m,p,s)
            unequal.append(ans)
            if p==s:
                same.append(ans)
            if p[:3]==s[:3]:
                assert limits[0] <= min(ans) <= max(ans) <= limits[1]
    assert all((min(z), max(z))==limits for z in zip(*same))
    assert all(min(z)==min(unpaired) for z in zip(*unequal))
    return limits,min(unpaired)


def thresholds(K,M,S):
    # Column order is (base, low, high). All adverse tails in B are in
    # row 0. For a fixed coupling the worst ES gap is attained at -1%.
    assert all(not w for _,_,w in K[:3]+M[:3])
    assert min(b for _,b,_ in K[:3]) > max(b for _,b,_ in M[:3])
    for d in -e,e:
        k,m=loss(K,d),loss(M,d)
        assert min(m[:3]) > max(m[3:])
        assert k[2]>k[0]>k[1]>m[0]>m[1] and k[2]>m[2]>k[1]
        assert (k[0]>m[2]) == S and k[0] != m[2]
        assert 0<k[1]-m[1]<min(k[0]-m[0], k[2]-m[2])
    k,m=loss(K,-e),loss(M,-e)
    # With free TV, the lowest K tail puts the maximum possible mass in
    # low. The highest M tail puts the maximum possible mass in high.
    q0 = (2*(r-e)+2*e*(k[0]-m[2])/(k[0]-k[1]) if S
          else 2*e*(k[0]-m[0])/(m[2]-m[0]))
    x=(r-q0/2,q0/2,0)
    y=(r-q0/2,0,q0/2)
    assert gap(k,m,matrix(q0,x),matrix(q0,y))[1] == 0
    # Global lower bound: moving the row-0 probabilities at TV v alters
    # the high and low tail masses by at most v/2 each. Thus the largest
    # possible increase in M's tail integral is (v/2)*(m_high-m_low).
    v=2*e*(k[1]-m[1])/(m[2]-m[1])
    assert 0 < v < 2*e
    x=matrix(one_half,(0,r,0))
    y=matrix(one_half,(0,r-v/2,v/2))
    a,b=gap(k,m,x,y)
    assert tv(x,y)==v and a>0 and b==0
    # VaR with infinitesimal positive TV. The two left endpoints differ.
    cut=2*(r-e) if S else 2*e
    for step in (Q(1,10**6),Q(1,10**30)):
        q=cut if S else cut+2*step
        low=min(r-e,q/2)
        x=matrix(q,(r-e-low,low,e))
        y=matrix(q,(r-e-low,low-step,e+step))
        a,b=gap(k,m,x,y)
        assert a<0<b and tv(x,y)==2*step and min(gap(k,m,x,x))>0
    return cut,q0,v


def f6(a):
    return format(float(a),'.6f')


for i,cal in enumerate(sorted(set(x[0] for x in data))):
    for fam,ms in [('S',('base','pair_12','pair_34')),('D',('base','pair_13','pair_24'))]:
        K,M=(atoms(cal,h,ms) for h in ('kelly','markowitz'))
        j=product_extrema(K,M)
        b,u=common(K,M)
        print('ABC'[i],fam,'product VaR',*map(f6,j),'common VaR,ES',*map(f6,b),'unpaired min',f6(u))
        if i==1:
            print('VaR q cut, first ES q, global TV for ES',*thresholds(K,M,fam=='S'))
