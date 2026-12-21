"""Сверка градиента и отрицательного гессиана на трех искусственных точках"""
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
from fractions import Fraction as Q

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from search import system, terms

with localcontext() as ctx:
    ctx.prec = 64
    for case in range(3):
        c = [D(((i+case)%7)*2)/100 for i in range(16)]
        R = [[D(((i*s+i+s*3+case)%25)-12)/100 for i in range(16)] for s in range(60)]
        z = [D((i%3)+2)/100 for i in range(16)]
        z += [abs(x-y)+D("0.1") for x,y in zip(z,c)]
        e = D(case+1)/100
        mu = D(10)**-(case+3)

        f, u, v = Q(3,10_000), Q(1,10), Q(4,5)
        Z, cc = list(map(Q,z)), list(map(Q,c))
        rr = [list(map(Q,row)) for row in R]
        A = 1-f*(Q(e)+sum(Z[16:]))
        all_terms = [(A+sum(v*x for v,x in zip(row,Z[:16])), row+[-f]*16, Q(1,60)) for row in rr]
        basis = [[Q(int(i==j)) for i in range(32)] for j in range(32)]
        for i in range(16):
            x,d = Z[i], Z[16+i]
            ex,ed = basis[i], basis[16+i]
            all_terms += [
                (x, ex, Q(mu)),
                (u*A-x, [-e for e in ex[:16]]+[-u*f]*16, Q(mu)),
                (d-x+cc[i], [a-b for a,b in zip(ed,ex)], Q(mu)),
                (d+x-cc[i], [a+b for a,b in zip(ed,ex)], Q(mu)),
            ]
        all_terms += [(v*A-sum(Z[:16]), [Q(-1)]*16+[-v*f]*16, Q(mu))]

        _,g,H = system(("synthetic",case), z, list(terms(R,c,e)), mu)
        gd = max(abs(Q(val)-sum((w*row[k]/s for s,row,w in all_terms),Q(0))) for k,val in enumerate(g))
        hd = max(abs(Q(H[k][l])-sum((w*row[k]*row[l]/(s*s) for s,row,w in all_terms),Q(0)))
                 for k in range(32) for l in range(32))
        assert gd<Q(1,10**58) and hd<Q(1,10**58), (float(gd),float(hd))
        print("PASS exact analytic barrier derivatives", case, float(gd), float(hd))
