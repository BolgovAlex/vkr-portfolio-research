"""P37-B. Only artificial inputs. Exact signs of E log via products."""
from fractions import Fraction as Q
from itertools import product
from math import prod

if not __debug__:
    raise RuntimeError("Enable assertions")
c, eps, W = Q("1.0003"), Q("1e-9"), 100000
avg = lambda xs: sum(xs, Q(0)) / len(xs)


def robust(d):
    masks = [sum(d)] + [sum(d)-x for x in d]
    assert min(masks) == sum(d)-max(0, *d)
    return min(masks)


def payoff(x, y, limit=105):
    return (y-c*x) * (x <= limit)


def paired(g, q, m):
    # g[path][asset] is the net change per share.
    def wealth(row, v, k):
        return W + sum(x*n for i, (x,n) in enumerate(zip(row,v)) if i != k)
    cash, ratios = [], []
    for k in [None, *range(len(q))]:
        a, b = ([wealth(r,v,k) for r in g] for v in (q,m))
        assert min(a+b) > 0
        cash.append(avg(a)-avg(b))
        ratios.append(Q(prod(a), prod(b)))
    return cash, ratios


def select(scores, S, key):
    good = [q for q in scores if scores[q] > eps]
    if not good:
        return S
    top = max(scores[q] for q in good)
    return min((q for q in good if scores[q] >= top-eps), key=key)


def minimal():
    for flip in (False, True):
        X = (100,110)
        Y = [(102,98),(98,102)]
        if flip:
            Y.reverse()
        assert all(avg([y-c*x for x,y in zip(X,col)]) == Q("-5.0315")
                   for col in zip(*Y))
        assert avg([x*(x<=105) for x in X]) == 50 and c*105 == Q("105.0315")
        g = [[payoff(x,y) for y in row] for x,row in zip(X,Y)]
        cash, ratios = paired(g,(1,0),(0,1))
        if not flip:
            assert cash == [2,Q("1.015"),Q(".985")] and min(ratios)>1
            assert min(ratios) == Q(10000197,10000000)
        else:
            assert max(cash)<0 and max(ratios)<1
        print("minimal", flip, cash, ratios)
    X = [100,110,120]
    rates = [(2,0),(-2,2),(0,-2)]
    g = [[x*(1+Q(r,100)-c) for r in row] for x,row in zip(X,rates)]
    assert sorted(r[0] for r in rates)==sorted(r[1] for r in rates)
    assert [avg(col) for col in zip(*g)] == [Q(-299,3000)]*2
    g = [[v*(x<=105) for v in row] for x,row in zip(X,g)]
    cash, ratios = paired(g,(1,0),(0,1))
    assert cash == [Q(2,3),Q(1,100),Q(197,300)] and min(ratios)>1
    print("equal return marginals", cash)
    # Equal b and j for A and B. The log objective still needs joint outcomes.
    cash, ratios = paired([[20,-20],[-20,20]], (1,1),(2,0))
    assert cash == [0]*3
    assert ratios == [Q(W**2,W**2-1600), Q(W**2-400,W**2),
                      Q(W**2-400,W**2-1600)]
    assert W**2-400 > W**2-1600 and min(ratios)<1
    assert robust([2,0,0])==0 and robust([1,1,0])==1
    assert payoff(105,106)>0 and payoff(Q("105.01"),106)==0


def example(flip):
    # ID order C,D,Z,A,B. One native share each, identical marks and limits.
    U = list(product((0,1), repeat=5))
    T = lambda q: 100*sum(q)
    R = lambda q: 105*c*sum(q)
    budget = 500*Q(3,4)
    S = max((q for q in U if T(q)<=budget), key=lambda q:(T(q), q))
    a = (T(S)*100*2//100)/Q(100)
    assert (S,T(S),R(S),a)==((1,1,1,0,0),300,Q("315.0945"),6)
    allowed = [q for q in U if T(S)-a <= T(q) <= T(S) and R(q)<=W
               and all(abs(T(q[h])-T(S[h]))<=a for h in (slice(2),slice(2,5)))]
    assert len(allowed)==3 and len({(T(q),R(q)) for q in allowed})==1
    M = min(allowed,key=lambda q:(sum(100*abs(x-y) for x,y in zip(q,S)),q))
    assert M==S
    X = (106,104) if flip else (104,106)
    P = [(Q("100.03"),)*2+(80,102,96), (Q("100.03"),)*2+(98,96,106)]
    def variance(q):
        levels = [sum(n*y for n,y in zip(q,row))/T(q) for row in P]
        return (levels[0]-levels[1])**2/2
    A, B = (1,1,0,1,0), (1,1,0,0,1)
    assert [variance(q) for q in (M,A,B)]==[Q(9,5000),Q(1,5000),Q(1,1800)]
    candidates = [q for q in allowed if variance(M)-variance(q)>Q("1e-15")]
    assert set(candidates)=={A,B}
    rows = []
    for i,t in product(range(2), repeat=2):
        x = (100,100)+(X[i],)*3
        y = P[i][:2]+tuple(v*Q(X[t],100) for v in P[i][2:])
        rows.append((x,y))
    J = [[payoff(u,v) for u,v in zip(x,y)] for x,y in rows]
    F = [[v-c*u for u,v in zip(x,y)] for x,y in rows]
    j, f = ([avg(col) for col in zip(*mat)] for mat in (J,F))
    b, alpha = [], []
    for i in range(5):
        prices = [x[i] for x,y in rows]
        I = [int(x<=105) for x in prices]
        b.append(avg([x*ok for x,ok in zip(prices,I)]))
        alpha.append(b[i]/avg(prices))
        p = avg(I)
        cov = avg([(ok-p)*(r[i]-f[i]) for ok,r in zip(I,F)])
        assert j[i] == p*f[i]+cov
        selection = avg([(ok-alpha[i])*(r[i]-x*f[i]/avg(prices))
                         for ok,r,x in zip(I,F,prices)])
        assert j[i] == alpha[i]*f[i]+selection
    assert all(sum(x*n for x,n in zip(b,q))==252 for q in allowed)
    assert f[2:]==list(map(Q,("-11.5815","-1.0815","1.0185")))
    expected = ("-.5656","-1.6156","3.6344") if flip else ("-10.0156","1.5344","-1.6156")
    assert j[2:]==list(map(Q,expected))
    out = {}
    for label,v in (("F",f),("H",[a*z for a,z in zip(alpha,f)]),("J",j)):
        scores = {}
        for q in candidates:
            scores[q] = robust([(n-m)*z for n,m,z in zip(q,M,v)])
            if label!="H":
                cash, ratios = paired(J if label=="J" else F,q,M)
                assert scores[q]==min(cash)
                if label=="J":
                    assert (min(ratios)>1) == (q==(B if flip else A))
        win = select(scores,S,lambda q:(-T(q),R(q),q))
        assert win==(A if label=="J" and not flip else B)
        out[label] = (scores[A],scores[B])
        print("world", "-" if flip else "+", label, out[label], "winner", "A" if win==A else "B")
    assert out["F"] == (Q("-1.0815"),Q("1.0185"))
    assert out["J"] == ((Q("-1.6156"),Q(".5656")) if flip else (Q("1.5344"),Q("-1.6156")))
    cash, ratios = paired(J,B if flip else A,A if flip else B)
    assert min(cash)>0 and min(ratios)>1
    # Invariant joint cross-sectional marginals, and even the law of (P21,P22).
    return sorted(x for x,y in rows), sorted((P[i//2],y) for i,(x,y) in enumerate(rows)), b, f


minimal()
assert example(False)==example(True)
for d in product(range(-2,3),repeat=5):
    robust(d)
assert select({1:eps},0,int)==0
assert select({1:2*eps,2:3*eps},0,int)==1
assert select({1:2*eps,2:4*eps},0,int)==2
print("OK: 3125 stress vectors, 2 worlds x 32 vectors, 4 paths, 6 masks")
