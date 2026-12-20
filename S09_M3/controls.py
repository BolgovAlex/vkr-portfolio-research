"""Exact controls for the proposed rule. No historical optimization."""
from copy import deepcopy
from fractions import Fraction as Q
from source import F, U, V, need, read, select, MOP, CASES


def integer_proposal(n,p,nav,proven,lower,upper):
    """One exact-money synthetic example, not a consensus of representations.

    Here proven refers to x = n*p/nav in exact cash units. The implication
    does not hold for a separate binary64 variable, even at its own kink.
    No portfolio rule calls this helper.
    """
    need(0<=lower<=upper and p>0 and nav>0,'range')
    if proven:
        need(lower<=n*p/nav<=upper,'wrong account mapping')
        return n
    m=int(nav*lower/p)
    return m if nav*upper<(m+1)*p else None


def synthetic():
    # 30 copies of two returns. Check the derivative from the selling side.
    a=Q(1,10)
    n,p,nav=5,Q(1),Q(100)
    c=n*p/nav
    A=1-F*c
    examples={}
    for name,delta in [('equal',Q()),('strict_sale',Q(1,10**20))]:
        root=c-delta
        b=a*A/(A+2*a*root)
        def left(x):
            return (a/(A+a*x)-b/(A-b*x))/2
        q=(1/(A+a*c)+1/(A-b*c))/2
        need(left(root)==0 and left(c)-2*F*q<0,'two-sided derivative')
        need((left(c)<0)==bool(delta) and c<U*(1-F*delta),'sell boundary')
        lots=integer_proposal(n,p,nav,not delta,root,root)
        need(lots==n-int(bool(delta)),'hidden sale')
        examples[name]=dict(c=str(c),returns=[str(-F+a),str(-F-b)],x=str(root),
                            left=str(left(c)),right=str(left(c)-2*F*q),lots=lots)
    need(integer_proposal(n,p,nav,False,c-Q(1,10**20),c+Q(1,10**20)) is None,'unresolved crossing')
    examples['straddling']='UNKNOWN'
    # r=-f cancels sale cost for all x in [0,c]. Equality need not identify a trade.
    for x in (Q(),c/2,c):
        need(1-F*abs(x-c)-F*x==A,'flat')
    examples['flat']='[0,1/20]'
    # With one mandatory exit, the cap can coincide with a held position.
    exit_mass=Q(1,5)
    r=Q(3,100)
    for name,z,k in [('cap_buy',1,Q(1,20)),('cap_sell',-1,Q(1,5)),
                     ('cap_hold',0,U*(1-F*exit_mass))]:
        x=U*(1-F*exit_mass+F*z*k)/(1+U*F*z)
        after=1-F*(exit_mass+abs(x-k))
        gross=after+r*x
        beta=(r-F*z)/(gross*(1+U*F*z))
        width=F*(1/gross+U*beta)
        need((x-k)*z>0 if z else x==k,'trade sign')
        need(x==U*after<V*after and r/gross-beta==z*width and beta>0,'cap KKT')
        examples[name]=dict(current=str(k),x=str(x),beta=str(beta),h=str(width))
    return examples


def dated_tests():
    passed=[]
    for model,day,name,method,*_ in CASES:
        b=read(MOP+'nominal_backtest/result.json')['branches'][name]
        f=read(MOP+'nominal_forecast_tape/result.json')
        r=read(MOP+'monthly_rank_tape/result.json')
        expected=select(b,f,r,model,day,method)
        # Discard subsequent prices, fills and all signal records except the one in scope.
        b['fills']=b['submitted']=None
        b['daily']=[x for x in b['daily'] if x['date']==day]
        for table in (b,f,r):
            table['signals']={day:table['signals'][day]}
        need(select(b,f,r,model,day,method)==expected,'future dependency')
        for bad in ('rank','training'):
            ff,rr=deepcopy(f),deepcopy(r)
            if bad=='rank':
                rr['signals'][day]['complete_intervals'][-1][-1]=day
            else:
                ff['signals'][day]['last_train_exit']=day
            try:
                select(b,ff,rr,model,day,method)
            except ValueError:
                passed.append(model+' reject '+bad+' exit on signal')
            else:
                raise ValueError('accepted immature input')
        passed.append(model+' cut to signal')
    return passed
