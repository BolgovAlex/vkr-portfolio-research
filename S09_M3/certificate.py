"""Exact affine elimination, rational interval certificate and KKT sign tests."""
from fractions import Fraction as Q
from source import F, U, V, need

GRID=10**44
EPS=Q(1,GRID)
CLASS=Q(1,10**8)
MIN_GROSS=Q(1,10**9)


def down(x):
    return Q((x*GRID)//1,GRID)


def up(x):
    return -down(-x)


def near(x):
    return Q(round(x*GRID),GRID)


def string(x):
    a=round(x*GRID)
    high,low=divmod(abs(a),GRID)
    return ('-' if a<0 else '')+str(high)+('.%044d'%low).rstrip('0').rstrip('.')


def dot(a,b):
    return sum((x*y for x,y in zip(a,b,strict=True)),Q())


def transpose(a):
    return [list(row) for row in zip(*a,strict=True)]


def norm(v):
    return max(map(abs,v),default=Q())


def unit(n,i):
    return [Q(i==j) for j in range(n)]


def eliminate(A):
    """E A has identity in its pivot columns. E is the inverse pivot block."""
    n,m=len(A),len(A[0])
    rows=[list(map(Q,r))+unit(n,i) for i,r in enumerate(A)]
    piv=[]
    for j in range(m):
        k=len(piv)
        h=next((i for i in range(k,n) if rows[i][j]),None)
        if h is None:
            continue
        rows[k],rows[h]=rows[h],rows[k]
        rows[k]=[x/rows[k][j] for x in rows[k]]
        for i in range(n):
            if k!=i:
                rows[i]=[x-rows[i][j]*y for x,y in zip(rows[i],rows[k],strict=True)]
        piv.append(j)
        if len(piv)==n:
            break
    need(len(piv)==n,'singular equalities')
    return piv,[r[:m] for r in rows],[r[m:] for r in rows]


def rank_certificate(R):
    """An invertible minor modulo a prime certifies rank over the rationals."""
    p=1000000007
    a=[[(v.numerator*pow(v.denominator,-1,p))%p for v in (r-c for r,c in zip(row,R[0]))]
       for row in R[1:]]
    indices=list(range(1,len(R)))
    result=[]
    for i in range(len(R[0])):
        j=next((j for j in range(i,len(a)) if a[j][i]),None)
        need(j is not None,'rank not proved')
        indices[i],indices[j]=indices[j],indices[i]
        a[i],a[j]=a[j],a[i]
        result.append(dict(row=indices[i],pivot=a[i][i]))
        for k in range(i+1,len(a)):
            q=a[k][i]*pow(a[i][i],-1,p)%p
            a[k]=[(x-q*y)%p for x,y in zip(a[k],a[i])]
    return result


def affine(c,w,log):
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
    log.update(face=groups,active_total=total,exit_weight=string(sum(c[n:])))
    P=[i for i,g in enumerate(groups) if g not in ('hold','zero')]
    top=[i for i,g in enumerate(groups) if g.startswith('upper')]
    active=([-1] if total else [])+top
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


def mean_near(seq):
    # Two nearest grid projections cost at most EPS together.
    return near(sum(near(x) for x in seq)/60)


def include(a,B,y0,proof):
    """Certify a root before any enclosure refinements. No minimization."""
    d=len(y0)
    if not d:
        proof.update(dimension=0,exact_point=True,radius='0')
        return [],Q()
    G=[x+dot(b,y0) for x,b in zip(a,B)]
    need(min(G)>MIN_GROSS,'center gross')
    cols=transpose(B)
    f0=[mean_near(v/g for v,g in zip(column,G)) for column in cols]
    M=[[mean_near(x*y/(g*g) for x,y,g in zip(l,r,G)) for r in cols] for l in cols]
    C=[[near(x) for x in row] for row in eliminate(M)[2]]
    cn=max(sum(map(abs,row)) for row in C)
    inv_def=max(sum(abs(Q(i==j)-dot(row,col)) for j,col in enumerate(transpose(M)))
                for i,row in enumerate(C))+d*cn*EPS
    err=up((cn+1)*EPS)
    shift=[near(dot(row,f0)) for row in C]
    defect=norm(shift)+err
    rho=2*defect+Q(1,10**25)
    deviations=[]
    for g,b in zip(G,B):
        length=sum(map(abs,b))
        floor=g-length*rho
        need(floor>MIN_GROSS,'box gross')
        deviations.append(up(length*(1/floor**2-1/g**2)))
    variation=max(sum(up(abs(dot(row,b))*m) for b,m in zip(B,deviations))/60 for row in C)
    q=up(inv_def+variation)
    proof.update(dimension=d,approx_inverse=[[string(v) for v in r] for r in C],
                 inverse_defect_upper=string(up(inv_def)),defect_upper=string(defect),
                 initial_radius=string(rho),lipschitz_upper=string(q),
                 inclusion_slack_lower=string(down(rho-defect-q*rho)))
    need(q<1 and defect+q*rho<=rho,'contraction not proved')
    # The certified root is in the first cube. Bound that very same root
    # using the fixed contraction at centers inside the original cube.
    y,r=list(y0),rho
    trail=[]
    for _ in range(10):
        need(norm([s-t for s,t in zip(y,y0)])<=rho,'center outside cube')
        gross=[x+dot(b,y) for x,b in zip(a,B)]
        f=[mean_near(v/g for v,g in zip(column,gross)) for column in cols]
        z=[x+near(dot(row,f)) for x,row in zip(y,C)]
        nr=up(q*r+err)
        if nr>=r or norm([s-t for s,t in zip(z,y0)])>rho:
            break
        y,r=z,nr
        trail.append(string(r))
    proof.update(refinements=trail,radius=string(r),center=[string(t) for t in y])
    return y,r


def bounded(x,e=0):
    return [string(down(x-e)),string(up(x+e))]


def certificate(case,R,c,w):
    n=len(R[0])
    case['rank_minor']=rank_certificate(R)
    case['current_weights']=[str(x) for x in c]
    groups,P,sign,active,piv,E,x0,D,y0,t0,dt=affine(c,w,case)
    a=[1-F*t0+dot(row,x0) for row in R]
    B=[[dot(row,col)-F*t for col,t in zip(transpose(D),dt)] for row in R]
    proof=case['inclusion']={}
    y,r=include(a,B,y0,proof)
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
    need(sum(x)==V*A if -1 in active else sum(x)+sum(ex)<V*(A-ea),'total')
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
    # Pivot equations on moving names solve A_p^T mu = g_p - f q sign_p.
    rhs=[g[P[k]]-F*q*sign[k] for k in piv]
    erhs=[eg[P[k]]+F*eq for k in piv]
    mu={key:(dot(row,rhs),dot(list(map(abs,row)),erhs)) for key,row in zip(active,transpose(E))}
    zero=(Q(),Q())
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
    need(case['focus'] in slacks,'target not on hold face')
    case['status']='HOLD'
