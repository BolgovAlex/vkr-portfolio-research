"""Independent full-KKT interval review of R17. Derived from S09_M3/review.py.
Standard library only. Never imports trading, optimization or author M4 code."""
import argparse
import csv
from collections import Counter
from copy import deepcopy
from decimal import Decimal as D, localcontext, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction as Q
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from struct import pack

HERE = Path(__file__).resolve().parent
BASE = 'f434111fe22c259a61ba0f2f3e01042a452af96c'
TARGETS = {
    'H': ('2020-01-31', 'historical_standard', 'history', 'PEP', 'CUSIP.713448108'),
    'B': ('2020-04-30', 'boosted_standard', 'boosted_market', 'VZ', 'CUSIP.92343V104'),
}
MOP = 'research/mop_dynamic_policy/'
N2 = MOP+'lot_boundary_n2/package/'
F, A, B = Q(3, 10000), Q(1, 10), Q(4, 5)
RADIUS = Q(1, 10**10)
GRID = 10**42
MANIFEST = '8469ff54c2e5e97e45cc94d6314f87718b73717392e918b84e2622ae51d36f46'
HQ = 'a7544aed6d6a698286250bd105d0628d1f9bab8d'
ORIGINAL = 'ac4db4f7c462a917255d49c50b040f4197ee02f5ecc385d64aa65fa9f4a59666'
MODES = [(r,c) for r in ('separate','once') for c in ('exact','binary64')]


def check(ok, label):
    if not ok:
        raise ValueError(label)


def equal(got, expected, label):
    if got != expected:
        raise ValueError(label+' '+str(got)[:120]+' != '+str(expected)[:120])


def cut(x):
    """Floor onto grid, used only inside explicitly compensated bounds."""
    return Q((x*GRID).__floor__(), GRID)


def upper(x):
    return -cut(-x)


def decimal(x,up=False):
    with localcontext() as ctx:
        ctx.prec = 25
        ctx.rounding = ROUND_CEILING if up else ROUND_FLOOR
        return str(D(x.numerator)/D(x.denominator))


def digest(raw):
    return sha256(raw).hexdigest()


def unique(items):
    result = dict(items)
    equal(len(result),len(items),'duplicate')
    return result


def read(raw):
    return json.loads(raw,object_pairs_hook=unique)


def dot(a,b):
    return sum((x*y for x,y in zip(a,b,strict=True)),Q())


def interpolate(rank,quantiles,once):
    """Reconstruct binary64 operations by rounding exact fractions."""
    def rnd(t):
        return Q(float(t))
    x = list(map(Q,[0.,.05,.5,.95,1.]))
    low,mid,high = map(Q,quantiles)
    y = [max(Q(-1),rnd(low-rnd(rnd(mid-low)/6))), low, mid, high,
         rnd(high+rnd(rnd(high-mid)/6))]
    u = Q(rank)
    check(x[0]<=u<=x[-1] and -1<=low<=mid<=high,'interpolation input')
    if u in x:
        return y[x.index(u)]
    end = sum(v<u for v in x)
    slope = rnd(rnd(y[end]-y[end-1])/rnd(x[end]-x[end-1]))
    product = rnd(u-x[end-1])*slope
    return rnd(y[end-1]+(product if once else rnd(product)))


def rank_modulo(matrix):
    """A full-rank minor modulo p proves a nonzero exact minor."""
    p=2147483647
    a=[[1]+[(x.numerator * pow(x.denominator,-1,p)) % p for x in row] for row in matrix]
    n=len(a[0])
    for j in range(n):
        pivot=next((k for k in range(j,len(a)) if a[k][j]),None)
        check(pivot is not None,'rank')
        a[pivot],a[j]=a[j],a[pivot]
        v=pow(a[j][j],-1,p)
        for i in range(j+1,len(a)):
            coeff=a[i][j]*v % p
            a[i][j:]=[(x-coeff*y)%p for x,y in zip(a[i][j:],a[j][j:],strict=True)]
    return n


def inverse(matrix):
    """Exact inverse of a rational surrogate for the full KKT Jacobian."""
    n=len(matrix)
    a=[row+[Q(i==k) for k in range(n)] for i,row in enumerate(matrix)]
    for j in range(n):
        k=next((i for i in range(j,n) if a[i][j]),None)
        check(k is not None,'singular preconditioner')
        a[j],a[k]=a[k],a[j]
        a[j]=[v/a[j][j] for v in a[j]]
        for k in range(n):
            if k!=j and a[k][j]:
                a[k]=[v-a[k][j]*u for v,u in zip(a[k],a[j],strict=True)]
    return [r[n:] for r in a]


def bracket_average(items):
    """Lower bound and per-mean rounding error, valid for signed summands."""
    vals=list(items)
    equal(len(vals),60,'scenario count')
    return sum(cut(x) for x in vals)/len(vals),Q(1,GRID)


def weighted_error(center,delta,row):
    """Bound change of E[row/G] over a box, using a per-scenario bound."""
    z,e=bracket_average(a/g for a,g in zip(row,center,strict=True))
    drift=sum(upper(abs(a)*d/(g*(g-d))) for a,g,d in zip(row,center,delta,strict=True))/60
    return z,e+drift


def synthetic():
    # r=(y +/- f)/(1-c*y) gives (r -/+ f)/(1+c*r) = y exactly.
    c=Q(1,20)
    amp=Q(1,10)
    eps=Q(1,10**20)
    for sign in [-1,1]:
        for movement in [-eps,0,eps]:
            ys=(amp,-amp+movement)
            rs=[(y+sign*F)/(1-y*c) for y in ys]
            deriv=sum((r-sign*F)/(1+c*r) for r in rs)/2
            equal(deriv,movement/2,'signed one-sided derivative')
            check(len(set(rs))==2 and all(r>-1 for r in rs),'log curvature')
            other=sum((r+sign*F)/(1+c*r) for r in rs)/2
            check(sign*other>0,'opposite side')
            if sign==-1 and movement==-eps:
                # A strictly interior sale, however close to holding, crosses
                # the floor for one initial share. No changed ledger is run.
                check(sum((r+F)/(1-F*c) for r in rs)>0 and deriv<0,'sale')
            if sign==1 and movement==eps:
                check(deriv>0,'purchase')
    # Two positive returns. Active single-name cap on both sides, an
    # obligatory outside exit, and a distinct active-cap hold at exact equality.
    exit_mass=Q(3,100)
    for sign,c in [(1,Q(1,25)),(-1,Q(3,25)),(0,A*(1-F*exit_mass))]:
        x=A*(1+sign*F*c-F*exit_mass)/(1+sign*A*F)
        equal((x>c)-(x<c),sign,'active cap side')
        after=1-F*(abs(x-c)+exit_mass)
        equal(x,A*after,'cap postfee')
        check(x<B*after,'risky cap slack')
        r=(Q(1,100),Q(1,10))
        d=sum(t/(after+x*t) for t in r)/2
        q=sum(1/(after+x*t) for t in r)/2
        beta=(d-sign*F*q)/(1+sign*A*F)
        h=F*(q+A*beta)
        check(beta>0 and h!=F,'cap multiplier')
        equal(d-beta,sign*h,'cost both sides')
        check(after!=1-F*abs(x-c),'outside sale included')
    # A flat sell branch at r=-f does not imply a mandatory hold.
    c=Q(1,20)
    capitals={1-F*abs(x-c)-F*x for x in (Q(),c/2,c)}
    equal(capitals,{1-F*c},'equality and nonuniqueness')
    check(1-F*c-F*(2*c)<1-F*c,'strictly worse buy')
    return {'nonunique_no_rounding':True,'strict_perturbation': str(eps), 'two_sides_equal_and_flanking':6,
            'binding_cap_hold_buy_sell':3,'sale_below_one_share':True}




def inclusion(matrix,current,classes,upper_names,active,center,lam,beta,case):
    """Primal/dual KKT inclusion with a common, precommitted 1e-10 radius.

    Equations on every nonzero non-held coordinate x_i are
      E[d_i/G] - sum_k A_ki mu_k = 0, A x = b,
      d_si = r_si - fee s_i, A_ki = a_ki + cap_k fee s_i.
    Here s_i=sign(x_i-c_i) on the face. The last rows include forced exits
    via the constant part of turnover when computing 1-fee*turnover.
    """
    t=RADIUS
    n=16
    check(len(current)>=n and min(current)>=0 and sum(current)<=1,'current')
    equal(len(matrix),60,'matrix rows')
    equal(len(classes),n,'classes')
    equal(len(center),n,'coordinates')
    equal(len(beta),n,'multipliers')
    check(min(map(min,matrix))>=-1,'gross lower bound')
    check(all(k in {'buy','sell','zero','hold'} for k in classes),'direction')
    free=[j for j,k in enumerate(classes) if k in ('buy','sell')]
    top=sorted(upper_names)
    check(set(top)<=set(free),'binding cap status')
    side=[{'zero':(1 if current[i]==0 else -1),'buy':1,'sell':-1,'hold':0}[v]
          for i,v in enumerate(classes)]
    x=[current[i] if v=='hold' else Q(0) if v=='zero' else center[i]
       for i,v in enumerate(classes)]
    q=len(free)
    check(len(set(top))==len(top),'face coordinates')
    check(all(i in top or val==0 for i,val in enumerate(beta)),'inactive beta')
    if not active:
        equal(lam,0,'inactive lambda')
    # Variables are free face weights, then the active multipliers.
    dependent=active and len(top)==8 and all(j in top or k=='zero' for j,k in enumerate(classes))
    equal(case['dependent_total'],dependent,'dependent total')
    # For 8 active issue caps and only zeros elsewhere their sum is exactly
    # the total constraint. Work with nu_i=lambda+beta_i and fixed lambda.
    keep=active and not dependent
    multipliers=([lam] if keep else [])+[(beta[j]+lam if dependent else beta[j]) for j in top]
    caps=([B] if keep else [])+[A]*len(top)
    rows=([[1]*n] if keep else [])+[[int(i==j) for i in range(n)] for j in top]
    a=[[r[i]+cap*F*side[i] for i in free] for r,cap in zip(rows,caps,strict=True)]
    m=len(rows)
    turnover=sum(abs(x[i]-current[i]) for i in range(n))+sum(current[n:])
    after=1-F*turnover
    check(after>F*q*t and after-sum(x)>(1+F)*q*t,'funding')
    equality=[dot(r,x)-cap*after for r,cap in zip(rows,caps,strict=True)]
    coeff=[[r[i]-F*side[i] for i in free] for r in matrix]
    g=[after+dot(x,r) for r in matrix]
    delta=[sum(map(abs,r))*t for r in coeff]
    lower=min(y-e for y,e in zip(g,delta,strict=True))
    check(lower>Q(1,10**9),'scenario lower bound')
    values=[a for a in zip(*coeff,strict=True)]
    # Signed approximation to the center equations. Every per-scenario
    # floor has error < 1 / GRID. The equality rows are exact.
    residual=[]
    for i,vector in enumerate(values):
        v,_=bracket_average(d/y for d,y in zip(vector,g,strict=True))
        residual.append(v-dot([r[i] for r in a],multipliers))
    residual.extend(equality)
    # Derivative of the first q equations is -E[d d^T / G^2].
    # Each row sum of the matrix deviation is bounded by the mean
    # abs(d_i) ||d||_1 * ((g-delta)^-2 - g^-2), plus flooring.
    drift=[sum(map(abs,r))*(1/(y-e)**2-1/y**2)
           for r,y,e in zip(coeff,g,delta,strict=True)]
    jac=[]
    loss=[]
    for i,v in enumerate(values):
        row=[]
        for j,w in enumerate(values):
            if j<i:
                entry=jac[j][i]
            else:
                entry,_=bracket_average(-di*dj/y**2 for di,dj,y in zip(v,w,g,strict=True))
            row.append(entry)
        jac.append(row+[-r[i] for r in a])
        loss.append(Q(q,GRID)+sum(upper(abs(di)*z) for di,z in zip(v,drift,strict=True))/60)
    jac.extend([r+[Q()]*m for r in a])
    pre=inverse(jac)
    # Pre is the *exact* inverse of jac, hence the identity term cancels.
    radii=[]
    constants=[]
    shifts=[]
    for row in pre:
        shift=abs(dot(row,residual))+sum(map(abs,row[:q]))/GRID
        k=dot(list(map(abs,row[:q])),loss)
        constants.append(k)
        shifts.append(shift)
        radii.append(shift+t*k)
    if not constants:
        # All weights fixed, no active constraints. Check inequalities below.
        check(q==m==0,'stationary empty face')
        constants,shifts,radii=[Q()],[Q()],[Q()]
    check(max(constants)<1 and max(radii)<t,'independent KKT enclosure')
    # Once existence in the fixed box has been proved, ||z*-center|| <=
    # max(shift)/(1-max(k)). This tightening does not solve new equations.
    small=upper(max(shifts)/(1-max(constants)))
    check(small<=t,'center distance')
    # Along the proposed face the system is extended smoothly to the cube.
    # Require signs and all inactive slacks on the proved root enclosure.
    if not active:
        check(B*after-sum(x)>q*small*(1+B*F),'risky slack')
    for j,k in enumerate(classes):
        change=small if j in free else Q()
        if j not in top:
            check(A*after-x[j]>A*F*q*small+change,'issue slack')
        if j in free:
            check(x[j]>small and side[j]*(x[j]-current[j])>small,'direction and lower bound')
        elif k=='hold':
            check(x[j]>0,'positive hold')
    check(all(y>small for y in multipliers),'positive active duals')
    if dependent:
        check(lam>0 and all(beta[i]>small for i in top),'dependent dual split')
    delta=[sum(map(abs,r))*small for r in coeff]
    lower=min(y-e for y,e in zip(g,delta,strict=True))
    def overlap(pair,point,err,key):
        l,u=map(Q,pair)
        check(l<=u and l<=point+err and u>=point-err,'enclosure mismatch '+key)
    for i in range(n):
        overlap(case['x_bounds'][i],x[i],small if i in free else Q(),'x')
        overlap(case['beta_bounds'][i],beta[i],small if i in top else Q(),'beta')
    overlap(case['lambda_bounds'],lam,small if active else Q(),'lambda')
    overlap(case['turnover'],turnover,q*small,'turnover')
    overlap(case['after_fee'],after,F*q*small,'postfee')
    check(Q(1,10**9)<=Q(case['min_gross_lower'])<=min(y+e for y,e in zip(g,delta,strict=True)),
          'gross outside independent range')
    grad=[]
    for i in range(n):
        point,error=weighted_error(g,delta,[row[i] for row in matrix])
        grad.append((point,error))
        overlap(case['gradient_bounds'][i],point,error,'gradient')
    # Inactive-coordinate stationarity and strict margins at held names
    # over the certified enclosure. At zero, use the actual one-sided sign:
    # s=+1 when c=0, s=-1 for sale to zero when c>0.
    q0,qe=weighted_error(g,delta,[Q(1)]*60)
    width=F*(q0+B*lam+A*sum(beta))
    err=F*(qe+sum(caps)*small)
    overlap(case["q_bounds"],q0,qe,"q")
    overlap(case["h_bounds"],width,err,"h")
    check(width>err,'fee width')
    margins={}
    for i,k in enumerate(classes):
        if i in free:
            continue
        d0,de=grad[i]
        net=d0-lam
        ne=de+(small if active else Q())
        if k=='hold':
            margin=width-err-abs(net)-ne
        else:
            margin=side[i]*width-err-net-ne
        check(margin>0,'inactive or holding margin')
        key=case['ids'][i]
        published=case['margin'] if k=='hold' else case['zero_slack']
        check(0<Q(published[key])<=margin+2*(err+ne),'overstated margin')
        margins[i]=margin
    if dependent:
        # Distinguish conservative feasibility bounds L <= lambda <= U
        # and a consistency check on the author's rounded midpoint.
        lower_i=[grad[i][0]-grad[i][1]-side[i]*width-err
                  for i,k in enumerate(classes) if k=='zero']
        upper_i=[grad[i][0]+grad[i][1]-side[i]*width+err
                  for i,k in enumerate(classes) if k=='zero']
        low_lo,low_hi=max([Q()]+lower_i),max([Q()]+upper_i)
        high_lo=min(multipliers)-small
        high_hi=min(multipliers)+small
        check(low_hi<lam<high_lo,'independent dual split')
        lo,hi=map(Q,case['dual_window'])
        check(lo<lam<hi and lo>=low_lo and hi<=high_hi,'dual window')
        check(abs(lam-(lo+hi)/2)<=Q(1,10**44),'split midpoint from rounded window')
    fields = dict(dim=q+m,center_error_upper=decimal(small,True),
        image_upper=decimal(upper(max(radii)),True),contraction_upper=decimal(upper(max(constants)),True),
        width_lower=decimal(cut(width-err)),capital_lower=decimal(cut(lower)),exits=len(current)-n,
        exit_weight=str(sum(current[n:])),total=active,dependent=dependent,caps=len(top),
        holds=sum(k=='hold' for k in classes),
        min_hold=decimal(cut(min(v for i,v in margins.items() if classes[i]=='hold')))
                 if 'hold' in classes else None,
        min_beta=decimal(cut(min(beta[i] for i in top)-small)) if top else None)
    intervals=[(x[i]-small,x[i]+small) if i in free else (x[i],x[i]) for i in range(n)]
    intervals.extend((Q(),Q()) for _ in current[n:])
    return fields, intervals, {case['ids'][i]:v for i,v in margins.items() if classes[i]=='hold'}




def checkedfile(path,h):
    data=path.read_bytes()
    equal(digest(data),h,str(path))
    return data


def csv_rows(data):
    return csv.DictReader(StringIO(data.decode('utf-8-sig')))


def sources(base):
    manifest=read(checkedfile(base/'S09_M4/inputs.json',MANIFEST))
    for path,h in manifest['files'].items():
        checkedfile(base/path,h)
    equal(manifest['HQ'],HQ,'R17 revision')
    equal(manifest['base'],BASE,'source revision')
    hq17=read((base/'research/hq_reviews/r17/inputs.json').read_bytes())
    for path in (N2+'decisions.csv',N2+'intervals.csv','research/hq_reviews/r15/lots.csv',
                 'tools/s09/conditional_path_2020.py'):
        checkedfile(base/path,hq17[path])
    hq=read((base/'research/hq_reviews/r16/inputs.json').read_bytes())
    equal(hq['base'],BASE,'HQ parent')
    frozen={
        'nominal_backtest':'99873c97ceb3b88ba49b83c26ba9443a7ad805855af1d8bc84bc813a41ec0e9d',
        'nominal_forecast_tape':'4f5c5d5d46985fbc1a904326941790dad72a15374f266644cca5833857b3f05d',
        'monthly_rank_tape':'66a6643cf7c0ae220ce9aa29f9182efcd45486a093e8d5cc2ae1d753c09d58f1',
    }
    inputs={}
    raw={}
    for folder,h in frozen.items():
        path=MOP+folder+'/result.json'
        equal(hq['files'][path],h,'HQ source')
        raw[folder]=read(checkedfile(base/path,h))
        inputs[path]=h
    for p in (MOP+'scenarios.py','tools/s07/allocation.py','tools/s09/conditional_path_2020.py'):
        checkedfile(base/p,hq['files'][p])
        inputs[p]=hq['files'][p]
    expected='336df061461e8e2104b0dd0037bca5bc7b23b4c5db883073552877b67820b9cf'
    rows=checkedfile(base/N2/'hq_lots.csv',expected)
    original=checkedfile(base/'research/hq_reviews/r15/lots.csv',expected)
    equal(rows,original,'N2 and HQ')
    inputs[N2+'hq_lots.csv']=expected
    interval_sha='df38025205cc6a11591b39bde3f54e4fd11bbdd2c047981a701b647fb596804b'
    inputs[N2+'intervals.csv']=interval_sha
    intervals=checkedfile(base/N2/'intervals.csv',interval_sha)
    equal(raw['nominal_forecast_tape']['input_sha256']['result.json'],frozen['monthly_rank_tape'],'rank linkage')
    anchor=read(checkedfile(base/'S09_M3/results.json',ORIGINAL))
    decisions=list(csv_rows((base/N2/'decisions.csv').read_bytes()))
    ordered=[(m,v[0]) for m,v in TARGETS.items()]
    for m in TARGETS:
        days=sorted(z['signal'] for z in decisions if z['model']==m)
        equal(len(days),12,'dates '+m)
        equal(len(set(days)),12,'unique dates '+m)
        equal(days,sorted(raw['nominal_backtest']['branches'][TARGETS[m][1]]['signals']),'calendar')
        equal((days[0],days[-1]),('2019-12-31','2020-11-30'),'window')
    rest=sorted((z['signal'],'HB'.index(z['model'])) for z in decisions if z['model'] in TARGETS
                and (z['model'],z['signal']) not in ordered)
    ordered+=[('HB'[j],day) for day,j in rest]
    equal(len(ordered),24,'state budget')
    profiles=list(csv_rows(intervals))
    near=list(csv_rows(rows))
    states={}
    for m,day in ordered:
        _,name,method,_,_=TARGETS[m]
        selected=[v for v in profiles if (v['model'],v['signal'])==(m,day)]
        prior={v['security_id']:v for v in near if (v['series'],v['signal'])==(name,day)}
        decision,=[v for v in decisions if (v['model'],v['signal'])==(m,day)]
        def snapshot(archive,ranks,forecast):
            equal((archive['forecast'],archive['method'],archive['order_policy']),
                  (method,'kelly','standard'),'branch')
            state=archive['signals'][day]
            mark,=[row for row in archive['daily'] if row['date']==day]
            batch,=[batch for t,_,batch in archive['submitted'] if t==day]
            equal(batch,state['full_local_orders'],'submitted rows')
            rank=ranks[day]
            data=forecast[day]
            return dict(ids=data['ids'],rank_ids=rank['ids'],ranks=rank['ranks'],
                symbol=rank['tickers'],training=data['last_train_exit'],quantiles=data['forecasts'][method],
                periods=rank['complete_intervals'],matched=rank['matched'],mass=rank['probability_per_row'],
                training_dates=data['training_dates'],mark=mark,archive=state,records=selected,prior=prior,
                day=day,model=m,decision=decision)
        archive=raw['nominal_backtest']['branches'][name]
        ranks=raw['monthly_rank_tape']['signals']
        forecasts=raw['nominal_forecast_tape']['signals']
        s=snapshot(archive,ranks,forecasts)
        short=dict(archive,signals={day:s['archive']},daily=[s['mark']],fills=None,
                   submitted=[[day,None,s['archive']['full_local_orders']]])
        equal(snapshot(short,{day:ranks[day]},{day:forecasts[day]}),s,'isolate original signal')
        states[m,day]=s
    return states,anchor,inputs


def dated(data):
    day=data['day']
    check(data['training_dates'][0]<=data['training_dates'][1]<data['training']<day and
          len(data['periods'])==len({r[0] for r in data['periods']})==60 and
          all(signal<entry<end<day for signal,entry,end in data['periods']),
          'future training outcome')
    ids=data['ids']
    equal(ids,data['rank_ids'],'rank order')
    equal((len(ids),len(set(ids)),len(data['quantiles'])),(16,16,16),'support')
    if day==TARGETS[data['model']][0]:
        _,_,_,ticker,security=TARGETS[data['model']]
        equal(data['symbol'][ids.index(security)],ticker,'ticker')
    equal((data['matched'],len(data['ranks']),data['mass']),(60,60,1/60),'scenario law')
    check(all(len(row)==16 for row in data['ranks']),'rank width')
    a=data['archive']
    shares={k:Q(n) for k,n in a['positions'].items()}
    extra=sorted(set(shares)-set(ids))
    order=ids+extra
    equal(set(a['targets']),set(order),'all coordinates including exits')
    check(all(v>0 and v.denominator==1 for v in shares.values()),'integral positions')
    mark=data['mark']
    equal(mark['date'],day,'close date')
    for field in ('nav_usd','settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd'):
        equal(Q(a[field]),Q(mark[field]),'daily '+field)
    nav=Q(mark['nav_usd'])
    equal(sum(Q(mark[k+'_usd']) for k in ('settled_cash','unsettled_sales','dividend_receivables',
                                            'marked_positions')),nav,'balance')
    quotes={}
    rows=data['records']
    equal(len(rows),2*len(order),'N2 length')
    submitted={k:Q(q) for k,q,_ in a['full_local_orders']}
    for k in order:
        records=[v for v in rows if v['security_id']==k]
        equal({v['direction'] for v in records},{'up','down'},'two cuts')
        for r in records:
            price=Q(r['mark_price_usd'])
            equal(quotes.setdefault(k,price),price,'repeated quote')
            check(price>0,'positive mark')
            held=shares.get(k,Q())
            equal(Q(r['held']),held,'N2 inventory')
            equal(r['mark_source'],'held_close' if held else 'signal_reference','mark source')
            equal(Q(r['saved_weight']),Q(a['targets'][k]),'N2 target')
            equal(Q(r['submitted_signed_before']),submitted.get(k,0),'N2 submitted')
            raw=nav*Q(a['targets'][k])/price
            equal(Q(r['raw_target_shares_exact']),raw,'N2 price')
            equal(Q(r['raw_target_lots']),int(raw),'target lots')
            equal(Q(r['raw_signed_before']),int(raw)-held,'signed lots')
    equal(sum(shares[k]*quotes[k] for k in shares),Q(mark['marked_positions_usd']),'equity')
    prior=data['prior']
    for security,row in prior.items():
        equal(Q(row['price_usd']),quotes[security],'HQ price')
        equal(Q(row['held']),shares[security],'HQ units')
        equal(Q(row['signed_order']),submitted.get(security,0),'HQ submission')
        equal(Q(row['target_shares_minus_held']),
              nav*Q(a['targets'][security])/quotes[security]-shares[security],'HQ distance')
    decision=data['decision']
    for x,y in [('nav_usd','nav_usd'),('cash_usd','settled_cash_usd'),
                ('marked_equity_usd','marked_positions_usd'),('receivables_usd','dividend_receivables_usd'),
                ('unsettled_usd','unsettled_sales_usd')]:
        equal(Q(mark[y]),Q(decision[x]),'decision '+x)
    equal(len(order),int(decision['targets']),'keys')
    equal(len(extra),int(decision['held_outside_forecast']),'forced exits')
    equal(len(prior),int(decision['near_held_hq']),'historical list')
    positions=[shares.get(k,Q())*quotes[k]/nav for k in order]
    target=[Q(a['targets'][k]) for k in order]
    return positions,target,quotes,order


def classify(positions,target):
    # This is solely a hypothesis, never an acceptance tolerance.
    guess=Q(1,10**8)
    after=1-F*sum(abs(v-w) for v,w in zip(positions,target,strict=True))
    active=abs(sum(target)-B*after)<=guess
    groups=[]
    for i,w in enumerate(target[:16]):
        at_cap=abs(w-A*after)<=guess
        if abs(w)<=guess:
            groups.append('zero')
        elif positions[i]>0 and abs(w-positions[i])<=guess:
            check(not at_cap,'cap and holding')
            groups.append('hold')
        else:
            groups.append(('upper_' if at_cap else '')+('buy' if w>positions[i] else 'sell'))
    return groups,active


def make_matrix(data,once):
    return [[interpolate(t,q,once) for t,q in zip(row,data['quantiles'],strict=True)]
            for row in data['ranks']]


def published_state(model,state,actual):
    _,branch,method,_,_=TARGETS[model]
    expected=dict(model=model,day=state['day'],branch=branch,forecast=method,
        ids=state['ids'],tickers=state['symbol'],training_dates=state['training_dates'],
        last_train_exit=state['training'],last_rank_exit=max(row[-1] for row in state['periods']),
        outside=sorted(set(state['archive']['positions'])-set(state['ids'])))
    for k,v in expected.items():
        equal(actual[k],v,'published '+k)
    for k,p in [('nav_usd','nav'),('available_usd','settled_cash'),('claims_usd','dividend_receivables'),
                ('unsettled_usd','unsettled_sales')]:
        equal(Q(actual[k]),Q(state['mark'][p+'_usd']),'published '+k)
    equal(set(actual['positions']),set(expected['outside']+state['ids']),'published names')
    for row in state['records']:
        v=actual['positions'][row['security_id']]
        equal(v['mark_source'],row['mark_source'],'published mark')
        for k,r in [('held','held'),('price','mark_price_usd'),('archived_weight','saved_weight'),
                    ('raw_delta','raw_signed_before'),('submitted','submitted_signed_before')]:
            equal(Q(v[k]),Q(row[r]),'published '+k)


def check_case(state,positions,target,mat,hashcode,case):
    model=case['model']
    equal((model,case['day']),(state['model'],state['day']),'state key')
    equal(case['ids'],state['ids'],'column label')
    equal(case['sha256'],hashcode,'matrix digest')
    current=positions if case['current']=='exact' else list(map(lambda x:Q(float(x)),positions))
    equal(list(map(Q,case['current_weights'])),current,'current source')
    face,active=classify(positions,target)
    equal(case['face'],face,'archival hypothesis')
    equal(case['active_total'],active,'active risky bound')
    check(len(current)==len(target) and all(t==0 for t in target[16:]),
          'forced residual')
    check(case['status']=='PASS','unproved status')
    center=list(map(Q,case['x']))
    beta=list(map(Q,case['beta']))
    lam=Q(case['lambda'])
    for j,k in enumerate(face):
        if k=='hold':
            check(abs(center[j]-current[j])<=RADIUS,'hold center')
        elif k=='zero':
            check(abs(center[j])<=RADIUS,'zero center')
    classes=[k.removeprefix('upper_') for k in face]
    top=[i for i,k in enumerate(face) if k.startswith('upper_')]
    result,bounds,margins=inclusion(mat,current,classes,top,active,center,lam,beta,case)
    equal(set(case['margin']),set(margins),'held keys')
    equal(set(case['zero_slack']),{case['ids'][i] for i,k in enumerate(face) if k=='zero'},'zeros')
    return result,bounds,margins


def agreement(reports,n,price,nav):
    """Intersection is insufficient. Every box must lie in the same whole-share cell."""
    if len(reports)!=4 or any(v is None for v in reports):
        return 'UNKNOWN_PROOF',None
    if all(v[0]=='hold' for v in reports):
        for (r,mode),(_,l,u) in zip(MODES,reports,strict=True):
            c=n*price/nav
            expected=c if mode=='exact' else Q(float(c))
            equal((l,u),(expected,expected),'unrounded hold conditional on accounting provenance')
        check(n>0,'non-trivial HOLD')
        return 'HOLD',n
    lo=min(v[1] for v in reports)
    hi=max(v[2] for v in reports)
    k=int(lo*nav/price)
    if lo<0 or not k*price<=nav*lo or nav*hi>=(k+1)*price:
        return 'UNKNOWN_CELL',None
    return 'CELL',k


def inspect_key(state,k,j,p,target,price,proofs,groups):
    model,day=state['model'],state['day']
    a=state['archive']
    nav=Q(a['nav_usd'])
    held=int(Q(a['positions'].get(k,0)))
    labels=groups+['exit']*max(0,len(p)-16)
    group=labels[j]
    ranges=[]
    slacks=[]
    for proof in proofs:
        if proof is None:
            ranges.append(None)
            continue
        _,bounds,margins=proof
        lo,hi=bounds[j]
        ranges.append((group,lo,hi))
        if k in margins:
            slacks.append(margins[k])
    reason,lots=agreement(ranges,held,price,nav)
    if reason=='HOLD':
        equal(len(slacks),4,'strict margins')
        check(min(slacks)>0,'minimum slack')
    c=p[j]
    def as_lots(q):
        with localcontext() as ctx:
            ctx.prec=40
            return int(D(a['nav_usd'])*D(q)/(D(price.numerator)/D(price.denominator)))
    saved=int(target[j]*nav/price)
    equal(saved,as_lots(a['targets'][k]),'archived raw')
    binary=Q(float(c))
    if group=='zero' and held:
        group='liquidation'
    lo=hi=''
    if None not in ranges:
        lo=decimal(min(v[1] for v in ranges)*nav/price)
        hi=decimal(max(v[2] for v in ranges)*nav/price,True)
        if reason=='CELL':
            check(int(Q(lo))==int(Q(hi))==lots,'rounded share enclosure')
    ticker=state['symbol'][j] if j<16 else ''
    return dict(model=model,signal=day,security_id=k,ticker=ticker,group=group,prior=int(k in state['prior']),
                lower_shares=lo,upper_shares=hi,
                held=held,exact=int(c*nav/price),binary=int(binary*nav/price),
                string=as_lots(str(float(c))),archive=saved,verdict=reason,lots=lots,
                slack_lower=decimal(cut(min(slacks))) if reason=='HOLD' else '')


def near_sale_tests():
    n=1
    price,nav=Q(5),Q(100)
    c=price/nav
    exact=[('hold',c,c) if mode=='exact' else ('hold',Q(float(c)),Q(float(c))) for _,mode in MODES]
    equal(agreement(exact,n,price,nav),('HOLD',1),'hold')
    equal(agreement(exact[:3]+[None],n,price,nav),('UNKNOWN_PROOF',None),'incomplete')
    equal(agreement([('sell',c-Q(1,10**20),c)]*4,n,price,nav),('UNKNOWN_CELL',None),'strict right')
    equal(agreement(exact[:3]+[('sell',c-Q(1,10**25),c-Q(1,10**25))],n,price,nav),
          ('UNKNOWN_CELL',None),'no majority vote')
    a=Q(1,25)
    after=1-F*c
    for exp in [20,65]:
        x=c-Q(1,10**exp)
        b=a*after/(after+2*a*x)
        def slope(y):
            return a/(after+a*y)-b/(after-b*y)
        check(x>0 and slope(0)>0 and slope(c)<0 and slope(x)==0,'strict sell')
        equal(agreement([('sell',x,x)]*4,n,price,nav),('CELL',0),'legitimate sale')
    return ['strict-open-cell','missing-witness','no-majority','sale-1e-20','sale-1e-65']


def key_row(s,case):
    return s['model'],s['day'],case['rounding'],case['current']


def compare_anchor(state,records,anchor):
    """Match the two earlier dates and matrix receipts before accepting a new claim."""
    m,day=state['model'],state['day']
    if day!=TARGETS[m][0]:
        return
    old,=[r for r in anchor['states'] if r['model']==m]
    for k,v in records['state'].items():
        equal(v,old[k],'M3 saved state '+k)
    rows=[z for z in anchor['cases'] if z['model']==m]
    for r in records['cases']:
        previous,=[z for z in rows if (z['rounding'],z['current'])==(r['rounding'],r['current'])]
        for field in ('day','ids','sha256','face','current_weights','active_total'):
            equal(previous[field],r[field],'M3 '+field)
        equal((previous['status'],r['status']),('HOLD','PASS'),'M3 hold')
        focus=TARGETS[m][-1]
        equal(r['face'][r['ids'].index(focus)],'hold','focal retention')
        for field in ('x_bounds','beta_bounds','gradient_bounds'):
            for a,b in zip(previous[field],r[field],strict=True):
                check(max(Q(a[0]),Q(b[0]))<=min(Q(a[1]),Q(b[1])),'M3 conflict '+field)
        for field in ('lambda_bounds','h_bounds','q_bounds'):
            a,b=previous[field],r[field]
            check(max(Q(a[0]),Q(b[0]))<=min(Q(a[1]),Q(b[1])),'M3 conflict '+field)


def independent_matrix(state,mode,records):
    mat=make_matrix(state,mode=='once')
    equal(mat,[[Q(v) for v in row] for row in records['matrices'][mode]],'scenario interpolation')
    equal(rank_modulo(mat),17,'full rank [1,R]')
    h=digest(pack('<960d',*(float(x) for row in mat for x in row)))
    return mat,h


def reject(log,topic,fn):
    try:
        fn()
    except ValueError as exc:
        log[topic]=str(exc)[:65]
    else:
        raise ValueError('mutation accepted '+topic)


def challenges(state,matrices,case,log):
    m=state['model']
    focus=TARGETS[m][-1]
    p,target,_,_=dated(state)
    for problem in ['future_rank','future_label','wrong_price']:
        forged=deepcopy(state)
        if problem=='future_rank':
            forged['periods'][-1][-1]=state['day']
        elif problem=='future_label':
            forged['training']=state['day']
        else:
            for row in forged['records']:
                if row['security_id']==focus:
                    row['mark_price_usd']=str(Q(row['mark_price_usd'])+Q(1,100))
        reject(log,m+'_'+problem,lambda:dated(forged))
    matrix,h=matrices['separate']
    reject(log,m+'_other_rounding',lambda:check_case(state,p,target,*matrices['once'],case))
    bad=deepcopy(case)
    bad['face'][state['ids'].index(focus)]='sell'
    reject(log,m+'_false_sale',lambda:check_case(state,p,target,matrix,h,bad))
    bad=deepcopy(case)
    bad['beta'][case['face'].index('upper_buy')]='-1'
    reject(log,m+'_issue_dual',lambda:check_case(state,p,target,matrix,h,bad))
    reject(log,m+'_missing_exit',lambda:check_case(state,p[:-1],target,matrix,h,case))
    check(sum(p[16:])>0,'nonempty exit challenge')
    # Bypass pin checks only to ensure the actual full KKT equations see
    # a missing turnover cost even when the candidate points are unchanged.
    def omit_exit():
        classes=[g.removeprefix('upper_') for g in case['face']]
        caps=[i for i,g in enumerate(case['face']) if g.startswith('upper_')]
        return inclusion(matrix,p[:16],classes,caps,case['active_total'],list(map(Q,case['x'])),
                         Q(case['lambda']),list(map(Q,case['beta'])),case)
    reject(log,m+'_ignored_exit_cost',omit_exit)


def prove_one(base,key,state,anchor,log):
    model,day=key
    path=base/'S09_M4/certificates'/f'{model}_{day}.json'
    body=path.read_bytes()
    record=read(body)
    p,target,prices,order=dated(state)
    positions=state['archive']['positions']
    published_state(model,state,record['state'])
    equal([(e['rounding'],e['current']) for e in record['cases']],MODES,'one proof per combination')
    compare_anchor(state,record,anchor)
    matrices={mode:independent_matrix(state,mode,record) for mode in ('separate','once')}
    summary,proofs=[],[]
    groups,active=classify(p,target)
    for case in record['cases']:
        equal((case['model'],case['day']),key,'case key')
        mode=case['rounding']
        if case['status']=='UNKNOWN':
            check(case.get('first_unproved'),'unknown without reason')
            proofs.append(None)
            info=dict(verdict='UNKNOWN',reason=case['first_unproved'])
        else:
            proof=check_case(state,p,target,*matrices[mode],case)
            info=dict(verdict='PASS',**proof[0])
            proofs.append(proof)
        summary.append(dict(model=model,signal=day,rounding=mode,current=case['current'],**info))
    details=[]
    for j,k in enumerate(order):
        row=inspect_key(state,k,j,p,target,prices[k],proofs,groups)
        if row['verdict']=='HOLD':
            check(positions.get(k) is not None,'missing positive position')
        details.append(row)
    if day==TARGETS[model][0]:
        challenges(state,matrices,record['cases'][0],log)
        focus=TARGETS[model][-1]
        note,=[d for d in details if d['security_id']==focus]
        target_lots={'H':29,'B':179}[model]
        equal((note['lots'],note['exact'],note['binary'],note['string'],note['archive']),
              (target_lots,target_lots,target_lots-1,target_lots-int(model=='B'),target_lots-1),
              'M3 boundary')
    return summary,details,digest(body)


def weakest_test(states,lots,base,rejected,cases):
    best=min((Q(r['slack_lower']),r['model'],r['signal'],r['security_id']) for r in lots if r['verdict']=='HOLD')
    slack,m,day,k=best
    data=read((base/'S09_M4/certificates'/f'{m}_{day}.json').read_bytes())
    # Invalid claim on the same archived face. A large overstatement of the
    # smallest slack must fail even if all witness coordinates remain intact.
    state=states[m,day]
    p,target,_,_=dated(state)
    measured=[v for v in cases if (v['model'],v['signal'])==(m,day) and v.get('min_hold') is not None]
    choice=min(measured,key=lambda r:Q(r['min_hold']))
    equal(Q(choice['min_hold']),slack,'weakest case')
    entry,=[z for z in data['cases'] if (z['rounding'],z['current'])==(choice['rounding'],choice['current'])]
    forged=deepcopy(entry)
    forged['margin'][k]=str(2*Q(entry['margin'][k]))
    mat,h=independent_matrix(state,entry['rounding'],data)
    reject(rejected,'weakest_double_margin',lambda:check_case(state,p,target,mat,h,forged))
    return dict(model=m,signal=day,security_id=k,slack_lower=decimal(slack),
                rounding=entry['rounding'],current=entry['current'])


def totals(rows):
    return dict(keys=len(rows),classes=dict(sorted(Counter(r['group'] for r in rows).items())),
        verdicts=dict(sorted(Counter(r['verdict'] for r in rows).items())),
        prior=sum(r['prior'] for r in rows),
        extra_holds=[(r['signal'],r['security_id']) for r in rows if r['verdict']=='HOLD' and not r['prior']],
        omitted_from_hold=[(r['signal'],r['security_id']) for r in rows if r['verdict']!='HOLD' and r['prior']],
        minus_one_at_hold={variant:sum(r['verdict']=='HOLD' and r[variant]==r['held']-1 for r in rows)
                           for variant in ('exact','binary','string','archive')})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=HERE.parent)
    parser.add_argument('--out',type=Path,help='write review.json and review_lots.csv into a separate directory')
    args=parser.parse_args()
    base=args.base
    states,anchor,pins=sources(base)
    output=dict(sha256=MANIFEST,core=pins,optimizer_calls=0,engine_calls=0,base=HQ,
                radius=decimal(RADIUS),grid='1E-42',rank_modulus=2147483647,
                causal_isolation=True,mutations={},cases=[],receipts={})
    rows=[]
    for key,state in states.items():
        summary,details,receipt=prove_one(base,key,state,anchor,output['mutations'])
        output['cases'].extend(summary)
        output['receipts']['_'.join(key)]=receipt
        rows.extend(details)
    equal(len(output['cases']),96,'budget')
    equal(len({(v['model'],v['signal'],v['security_id']) for v in rows}),440,'coordinates')
    output['weakest']=weakest_test(states,rows,base,output['mutations'],output['cases'])
    output['synthetic']=dict(**synthetic(),lot_tests=near_sale_tests())
    output['totals']={}
    output['changed_nonholds']=[]
    for r in rows:
        if r['verdict']=='CELL' and r['lots']!=r['archive']:
            tag='_'.join([r['model'],r['signal'],r['ticker']])
            v=Q(r['upper_shares'])
            u=Q(r['lower_shares'])
            reject(output['mutations'],tag+'_restore_raw',lambda:check(r['archive']<=u<=v<r['archive']+1,'archive outside certified cell'))
            output['changed_nonholds'].append(tag)
    for m,count,size in [('H',229,38),('B',211,4)]:
        table=[r for r in rows if r['model']==m]
        equal(len(table),count,'book size')
        equal(sum(r['prior'] for r in table),size,'R15 size')
        output['totals'][m]=totals(table)
    raw=StringIO()
    writer=csv.DictWriter(raw,fieldnames=list(rows[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    table=raw.getvalue().encode()
    output['lots_sha256']=digest(table)
    data=(json.dumps(output,indent=2,sort_keys=True,allow_nan=False)+'\n').encode()
    if args.out:
        args.out.mkdir(exist_ok=True,parents=True)
        for name,value in [('review.json',data),('review_lots.csv',table)]:
            (args.out/name).write_bytes(value)
    else:
        equal((base/'S09_M4/review.json').read_bytes(),data,'arithmetic reproduction')
        equal((base/'S09_M4/review_lots.csv').read_bytes(),table,'lot reproduction')
    print('PASS 96 checks, 440 keys, %d rejected mutations, no solver/engine'%len(output['mutations']))
    print('review.json',digest(data))
    print('review_lots.csv',digest(table))


if __name__=='__main__':
    main()
