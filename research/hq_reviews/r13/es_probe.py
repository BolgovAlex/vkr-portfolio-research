"""Finite witnesses for the U5 question. Losses on fixed R12 model paths only."""
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
from pathlib import Path
import runpy
import sys

if not __debug__:
    raise RuntimeError("Run without -O")
code = Path(__file__).with_name("coupling.py")
assert sha256(code.read_bytes()).hexdigest() == "a083178aa27ed439a55febdb8d6364bb57abaa253d587e4ffe1b88a0df451884"
api = runpy.run_path(str(code))
T, A = Q(1,100), Q(1,9)
K, M = "kelly", "markowitz"


def expected_shortfall(x, m, p, d, write=1):
    tail = T
    cost = Q(0)
    atoms = [(x(m,i,j,d,write), p[i][j]) for i,j in product(range(3),repeat=2)]
    for loss, prob in sorted(atoms,reverse=True):
        used = min(prob,tail)
        cost += loss*used
        tail -= used
    assert tail == 0
    return cost/T


def tv(p,r):
    return sum(abs(a-b) for u,v in zip(p,r) for a,b in zip(u,v))/2


def main(sol):
    books = api["read"](sol)
    for day, family in product("ABC", ("series","separated")):
        x, var = api["groups"](books,day,family)
        if day != "B":
            # All possible worst 1% of K exceeds any M loss.
            lo = min(x(K,0,k,d,0)-x(M,i,j,d,1) for i,j,k,d in
                     product(range(3),range(3),range(3),(-T,T)))
            assert lo > 0
            print(day,family,"separation",api["usd"](lo))
            continue
        limits = []
        for d in (-T,T):
            for m in (K,M):
                vals = [x(m,0,j,d,1) for j in (1,0,2)]
                assert vals[2] > vals[1] > vals[0] > max(x(m,i,j,d,1) for i,j in product((1,2),range(3)))
                assert all(x(m,0,j,d,0)==x(m,0,j,d,1) for j in range(3))
            gap = x(K,0,1,d,1)-x(M,0,1,d,1)
            assert gap == min(x(K,0,j,d,1)-x(M,0,j,d,1) for j in range(3))
            spread = x(M,0,2,d,1)-x(M,0,1,d,1)
            assert 0 < gap < spread
            limits.append((2*T*gap/spread,d))
        threshold,d = min(limits)
        expected = {"series":Q(473281142,42818930575), "separated":Q(1285998259,111127509200)}
        assert threshold == expected[family] and d == -T
        p = [(0,A,0),(Q(1,4),(Q(1,4)-A)/2,Q(1,8)),(Q(1,4),(Q(1,4)-A)/2,Q(1,8))]
        api["validate"](p,Q(1,2))
        for eps in (-Q(1,10**18),0,Q(1,10**18)):
            r = api["cycle"](p,1,(threshold+eps)/2)
            api["validate"](r,Q(1,2))
            assert tv(p,r) == threshold+eps
            diff = expected_shortfall(x,K,p,d)-expected_shortfall(x,M,r,d)
            assert (diff==0 if not eps else diff*eps<0)
        print("B",family,"ES threshold",threshold,"at q=1/2 delta=-1/100")
        if family == "separated":
            first = (0,A-T,T)
            second = [(a-b)/2 for a,b in zip(api["marginals"](Q(1,2)),first)]
            p = [first,second,second]
            api["validate"](p,Q(1,2))
            for eps in (Q(1,10**6),Q(1,10**50)):
                r = api["cycle"](p,1,eps)
                api["validate"](r,Q(1,2))
                assert tv(p,r)==2*eps
                assert var(K,p,d,1)-var(M,r,d,1)==Q("-936.551925")
                assert expected_shortfall(x,K,p,d)-expected_shortfall(x,M,r,d)>0
    print("PASS threshold witnesses. No new portfolios.")


if __name__=="__main__":
    main(Path(sys.argv[1]))
