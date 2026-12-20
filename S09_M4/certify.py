"""R17 uses the frozen M3 arithmetic. A single nominal face for all four proofs.

Affine elimination and multiplier checks adapted from S09_M3/certificate.py.
Include dependent aggregate ceilings and accept certified non-holds.
"""
from fractions import Fraction as Q
from source import F, U, V, need
from certificate import (CLASS, EPS, MIN_GROSS, bounded, dot, down, eliminate,
                         include, mean_near, rank_certificate, string, transpose, unit, up)


def propose(c,w):
    """Propose exactly one face. Only the subsequent inequalities certify it."""
    n=16
    need(len(w)==len(c)>=n and min(c)>=0 and sum(c)<=1,'current')
    A=1-F*sum(abs(x-y) for x,y in zip(w,c))
    total=abs(sum(w)-V*A)<=CLASS
    groups=[]
    for x,k in zip(w[:n],c[:n]):
        upper=abs(x-U*A)<=CLASS
        sign='buy' if x>k else 'sell'
        if abs(x)<=CLASS:
            groups.append('zero')
        elif k and abs(x-k)<=CLASS:
            need(not upper,'overlapping hold and cap')
            groups.append('hold')
        else:
            groups.append(('upper_' if upper else '')+sign)
    need(not any(w[n:]),'nonzero exit target')
    return groups,total


def affine(c,w,proposal,log):
    n=16
    groups,total=proposal
    log.update(face=groups,active_total=total,exit_weight=string(sum(c[n:])))
    P=[i for i,g in enumerate(groups) if g not in ('hold','zero')]
    top=[i for i,g in enumerate(groups) if g.startswith('upper')]
    dependent=total and len(top)==8 and groups.count('zero')==8
    log['dependent_total']=dependent
    active=([-1] if total and not dependent else [])+top
    sign=[1 if groups[i].endswith('buy') else -1 for i in P]
    x0=[c[i] if g=='hold' else Q() for i,g in enumerate(groups)]
    # On this face T = fixed + sign' x_P, including full sales on zero caps.
    fixed=sum(c[n:])+sum(c[i] for i,g in enumerate(groups) if g=='zero')-dot(sign,[c[i] for i in P])
    rows=[]
    rhs=[]
    for k in active:
        cap=V if k==-1 else U
        rows.append([Q(k==-1 or i==k)+F*cap*s for i,s in zip(P,sign)])
        rhs.append(cap*(1-F*fixed)-(sum(x0) if k==-1 else 0))
    piv,reduced,E=eliminate(rows) if active else ([],[],[])
    free=[j for j in range(len(P)) if j not in piv]
    D=[[Q()]*len(free) for _ in range(n)]
    for j,index in enumerate(free):
        D[P[index]]=unit(len(free),j)
    for i,j in enumerate(piv):
        x0[P[j]]=dot(E[i],rhs)
        D[P[j]]=[-reduced[i][k] for k in free]
    for row,h in zip(rows,rhs):
        need(dot(row,[x0[i] for i in P])==h,'affine intercept')
        need(all(dot(row,[D[i][l] for i in P])==0 for l in range(len(free))),'affine slope')
    y0=[w[P[j]] for j in free]
    t0=fixed+dot(sign,[x0[i] for i in P])
    dt=[dot(sign,[D[i][j] for i in P]) for j in range(len(free))]
    log.update(pivot_indices=[P[j] for j in piv],free_indices=[P[j] for j in free])
    return groups,P,sign,active,piv,E,x0,D,y0,t0,dt


def certify(case,R,c,w,proposal):
    n=len(R[0])
    case['stage']='rank'
    case['rank_minor']=rank_certificate(R)
    case['current_weights']=[str(x) for x in c]
    case['stage']='face'
    groups,P,sign,active,piv,E,x0,D,y0,t0,dt=affine(c,w,proposal,case)
    a=[1-F*t0+dot(row,x0) for row in R]
    B=[[dot(row,col)-F*t for col,t in zip(transpose(D),dt)] for row in R]
    case['stage']='inclusion'
    proof=case['inclusion']={}
    y,r=include(a,B,y0,proof)
    case['stage']='primal'
    x=[z+dot(row,y) for z,row in zip(x0,D)]
    ex=[r*sum(map(abs,row)) for row in D]
    turnover=t0+dot(dt,y)
    et=r*sum(map(abs,dt))
    A=1-F*turnover
    ea=F*et
    need(A>ea and turnover>=et,'turnover')
    case.update(x=[string(z) for z in x],x_bounds=[bounded(z,e) for z,e in zip(x,ex)],
                turnover=bounded(turnover,et),after_fee=bounded(A,ea))
    need(sum(abs(u-v) for u,v in zip(x,c[:n]))+sum(c[n:])==turnover,'turnover signs')
    need(sum(x)==V*A if case["active_total"] else sum(x)+sum(ex)<V*(A-ea),'total')
    for i,group in enumerate(groups):
        need(x[i]==U*A if i in active else x[i]+ex[i]<U*(A-ea),'ceiling '+str(i))
        if group=='hold':
            need(x[i]==c[i]>0 and not ex[i],'fixed')
        elif group=='zero':
            need(x[i]==ex[i]==0,'zero')
        else:
            need(x[i]>ex[i] and (x[i]-c[i] if group.endswith('buy') else c[i]-x[i])>ex[i],
                 'position or trade sign '+str(i))
    G=[z+dot(b,y) for z,b in zip(a,B)]
    dg=[r*sum(map(abs,b)) for b in B]
    need(all(g==A+dot(row,x) for g,row in zip(G,R)),'gross equality')
    minimum=min(g-e for g,e in zip(G,dg))
    need(minimum>=MIN_GROSS,'gross')
    # Every gradient is evaluated at the same enclosed root. Mean error includes
    # one grid projection per term and a final projection of the average.
    def moment(v):
        center=mean_near(t/g for t,g in zip(v,G))
        error=EPS+up(sum(up(abs(t)*e/(g*(g-e))) for t,e,g in zip(v,dg,G))/60)
        return center,error
    q,eq=moment([Q(1)]*60)
    g,eg=map(list,zip(*(moment(col) for col in transpose(R))))
    case['stage']='dual'
    # Pivot equations on moving names solve A_p^T mu = g_p - f q sign_p.
    rhs=[g[P[k]]-F*q*sign[k] for k in piv]
    erhs=[eg[P[k]]+F*eq for k in piv]
    mu={key:(dot(row,rhs),dot(list(map(abs,row)),erhs)) for key,row in zip(active,transpose(E))}
    zero=(Q(),Q())
    if case['dependent_total']:
        # Exactly eight ceilings. Their sum gives the binding total.
        # The reduced multipliers are nu_i=lambda+beta_i. The term in
        # turnover cost is v*lambda+u*sum(beta)=u*sum(nu).
        width=F*(q+U*sum(v for v,e in mu.values()))
        ew=F*(eq+U*sum(e for v,e in mu.values()))
        left=max([Q()]+[g[i]+eg[i]+(width if c[i] else -width)+ew
                       for i in range(n) if groups[i]=='zero'])
        right=min(v-e for v,e in mu.values())
        case['dual_window']=[string(up(left)),string(down(right))]
        need(left<right,'no strict multiplier interval')
        split=(left+right)/2
        mu={k:(v-split,e) for k,(v,e) in mu.items()}
        mu[-1]=(split,Q())
    lam,el=mu.get(-1,zero)
    beta,eb=map(list,zip(*(mu.get(i,zero) for i in range(n))))
    h=F*(q+V*lam+U*sum(beta))
    eh=F*(eq+V*el+U*sum(eb))
    case.update({'lambda':string(lam),'lambda_bounds':bounded(lam,el),'beta':[string(v) for v in beta],
         'beta_bounds':[bounded(z,e) for z,e in zip(beta,eb)],'q_bounds':bounded(q,eq),
         'h_bounds':bounded(h,eh),'min_gross_lower':string(down(minimum)),
         'gradient_bounds':[bounded(z,e) for z,e in zip(g,eg)]})
    need(all(v>e for v,e in mu.values()) and h>eh,'dual signs')
    slacks=case['margin']={}
    zero_slacks=case['zero_slack']={}
    for i,group in enumerate(groups):
        k=case['ids'][i]
        res,er=g[i]-lam-beta[i],eg[i]+el+eb[i]
        if group=='hold':
            slack=down(h-eh-abs(res)-er)
            slacks[k]=string(slack)
            need(slack>0,'unproved subgradient '+k)
        elif group=='zero':
            # At c=0 choose z=+1. Liquidating a positive holding fixes z=-1.
            slack=down((-h if c[i] else h)-eh-res-er)
            zero_slacks[k]=string(slack)
            need(slack>0,'lower multiplier '+k)
        else:
            s=1 if group.endswith('buy') else -1
            need(abs(res-s*h)<=er+eh,'stationarity '+k)
    case.update(stage='complete',status='PASS')
