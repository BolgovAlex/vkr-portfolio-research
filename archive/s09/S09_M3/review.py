"""Independent S09-M3 checks. Standard library only, no project imports."""
import argparse
import csv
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


def inclusion(matrix,current,classes,upper_names,active,center,lam,beta,focus,case):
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
    check(focus in range(n),'focus')
    side=[{'zero':(1 if current[i]==0 else -1),'buy':1,'sell':-1,'hold':0}[v]
          for i,v in enumerate(classes)]
    x=[current[i] if v=='hold' else Q(0) if v=='zero' else center[i]
       for i,v in enumerate(classes)]
    q=len(free)
    check(q>0 and len(set(top))==len(top),'face coordinates')
    check(all(i in top or val==0 for i,val in enumerate(beta)),'inactive beta')
    if not active:
        equal(lam,0,'inactive lambda')
    # Variables are free face weights, then the active multipliers.
    multipliers=([lam] if active else [])+[beta[j] for j in top]
    check(all(m>t for m in multipliers),'multiplier lower bound')
    caps=([B] if active else [])+[A]*len(top)
    rows=([[1]*n] if active else [])+[[int(i==j) for i in range(n)] for j in top]
    a=[[r[i]+cap*F*side[i] for i in free] for r,cap in zip(rows,caps,strict=True)]
    m=len(rows)
    turnover=sum(abs(x[i]-current[i]) for i in range(n))+sum(current[n:])
    after=1-F*turnover
    check(after>F*q*t and after-sum(x)>(1+F)*q*t,'funding')
    equality=[dot(r,x)-cap*after for r,cap in zip(rows,caps,strict=True)]
    if not active:
        check(B*after-sum(x)>q*t*(1+B*F),'risky slack')
    for j,k in enumerate(classes):
        change=t if j in free else Q()
        if j not in top:
            check(A*after-x[j]>A*F*q*t+change,'issue slack')
        if j in free:
            check(x[j]>t and side[j]*(x[j]-current[j])>t,'direction and lower bound')
        elif k=='hold':
            check(x[j]>0,'positive hold')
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
        for w in values:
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
    check(max(constants)<1 and max(radii)<t,'independent KKT enclosure')
    # Once existence in the fixed box has been proved, ||z*-center|| <=
    # max(shift)/(1-max(k)). This tightening does not solve new equations.
    small=upper(max(shifts)/(1-max(constants)))
    check(small<=t,'center distance')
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
    for i in range(n):
        point,error=weighted_error(g,delta,[row[i] for row in matrix])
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
        d0,de=weighted_error(g,delta,[row[i] for row in matrix])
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
    check(classes[focus]=='hold','focal hold')
    return dict(nonlinear_dimension=q+m,center_error_upper=decimal(small,True),
                hold_slack_lower={str(i):decimal(cut(margins[i])) for i in margins if classes[i]=='hold'},
                radius=decimal(t),image_upper=decimal(upper(max(radii)),True),
                contraction_upper=decimal(upper(max(constants)),True),
                fee_halfwidth_lower=decimal(cut(width-err)),
                gross_lower=decimal(cut(lower)),focus_slack_lower=decimal(cut(margins[focus])),
                minimum_other_slack_lower=decimal(cut(min(margins.values()))),
                forced_exits=len(current)-n,
                turnover_exit=str(sum(current[n:])),postfee_total_binding=active,
                active_name_caps=len(top),verdict='HOLD')


def checkedfile(path,h):
    data=path.read_bytes()
    equal(digest(data),h,str(path))
    return data


def csv_rows(data):
    return csv.DictReader(StringIO(data.decode('utf-8-sig')))


def sources(base):
    manifest=read(checkedfile(base/'S09_M3/inputs.json','868a35f40e144a8345757eeab2eddc1cc81c36bd2f9f41dd58380f69bdd1ab07'))
    equal(manifest['HQ'],'0f0996079f8d9bc5ee94ebf046bf205b9603a185','base R16')
    equal(manifest['control'],'4e4a029741f68c626d9d4da994c388840352b10f','control R16')
    equal(len(manifest['files']),30,'input count')
    for path,h in manifest['files'].items():
        checkedfile(base/path,h)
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
    states=select(raw,rows,intervals)
    noisy=deepcopy(raw)
    for model,(day,name,fc,ticker,security) in TARGETS.items():
        late='2020-05-01'
        branch=noisy['nominal_backtest']['branches'][name]
        branch['daily'].append({'date':late})
        branch['submitted'].append([late,None,None])
        branch['signals'][late]=None
        branch['fills']=None
        noisy['monthly_rank_tape']['signals'][late]=None
        noisy['nominal_forecast_tape']['signals'][late]=None
    equal(select(noisy,rows,intervals),states,'future data leaked')
    return states,inputs


def select(raw,rows,intervals):
    states={}
    for model,(day,name,fc,ticker,security) in TARGETS.items():
        archive=raw['nominal_backtest']['branches'][name]
        equal(archive['forecast'],fc,'forecast')
        equal(archive['method'],'kelly','objective')
        equal(archive['order_policy'],'standard','package')
        state=archive['signals'][day]
        mark,=[row for row in archive['daily'] if row['date']==day]
        batch,=[rows for t,_,rows in archive['submitted'] if t==day]
        equal(batch,state['full_local_orders'],'submitted rows')
        records=[r for r in csv_rows(intervals) if (r['model'],r['signal'])==(model,day)]
        prior,=[r for r in csv_rows(rows) if (r['signal'],r['series'],r['security_id'])==(day,name,security)]
        rank=raw['monthly_rank_tape']['signals'][day]
        data=raw['nominal_forecast_tape']['signals'][day]
        states[model]=dict(ids=data['ids'],rank_ids=rank['ids'],ranks=rank['ranks'],
            symbol=rank['tickers'],training=data['last_train_exit'],quantiles=data['forecasts'][fc],
            periods=rank['complete_intervals'],matched=rank['matched'],mass=rank['probability_per_row'],
            training_dates=data['training_dates'],
            mark=mark,archive=state,records=records,prior=prior)
    return states


def dated(model,data):
    day,_,_,ticker,security=TARGETS[model]
    check(data['training_dates'][0]<=data['training_dates'][1]<data['training']<day and
          len(data['periods'])==len({r[0] for r in data['periods']})==60 and
          all(signal<entry<end<day for signal,entry,end in data['periods']),
          'future training outcome')
    ids=data['ids']
    equal(ids,data['rank_ids'],'rank order')
    equal((len(ids),len(set(ids)),len(data['quantiles'])),(16,16,16),'support')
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
    equal(Q(prior['price_usd']),quotes[security],'HQ price')
    equal(Q(prior['held']),shares[security],'HQ units')
    equal(Q(prior['signed_order']),submitted.get(security,0),'HQ submission')
    positions=[shares.get(k,Q())*quotes[k]/nav for k in order]
    target=[Q(a['targets'][k]) for k in order]
    n=shares[security]
    x=positions[ids.index(security)]
    def lots(w):
        with localcontext() as ctx:
            ctx.prec=40
            price=D(quotes[security].numerator)/D(quotes[security].denominator)
            return int(D(a['nav_usd'])*D(w)/price)-int(n)
    lot=dict(archive=lots(a['targets'][security]),nearest_via_decimal=lots(str(float(x))),
             binary64_exact=int(Q(float(x))*nav/quotes[security])-int(n),
             exact=int(x*nav/quotes[security])-int(n))
    equal(lot['archive'],submitted.get(security,0),'archive lot')
    equal(lot['exact'],0,'integer hold')
    equal(Q(prior['target_shares_minus_held']),nav*target[ids.index(security)]/quotes[security]-n,'HQ distance')
    return positions,target,lot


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


def check_matrix(data,matrix,csv_bytes):
    lines=list(csv.reader(StringIO(csv_bytes.decode('utf-8'))))
    equal(lines[0],data['ids'],'column order')
    equal([[Q(float(x)) for x in row] for row in lines[1:]],matrix,'binary matrix')
    return digest(pack('<960d',*(float(x) for row in matrix for x in row)))


def published_state(model,state,lot,actual):
    day,branch,method,ticker,focus=TARGETS[model]
    expected=dict(model=model,day=day,branch=branch,forecast=method,focus=focus,symbol=ticker,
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
    tests=actual['lot_test']
    for k,r in [('exact_delta','exact'),('binary_ratio_delta','binary64_exact'),
                 ('binary_text_delta','nearest_via_decimal'),('archived_raw_delta','archive'),
                 ('archived_submitted_delta','archive')]:
        equal(tests[k],lot[r],'published lot '+k)
    x=Q(state['prior']['held'])*Q(state['prior']['price_usd'])/Q(state['mark']['nav_usd'])
    equal(Q(tests['exact_money']),x,'money weight')
    equal(Q(tests['binary_ratio']),Q(float(x)),'rounded weight')
    equal(tests['binary_text'],str(float(x)),'rounded repr')
    equal(Q(tests['n2_distance_shares']),Q(state['prior']['target_shares_minus_held']),'archived distance')


def check_case(state,positions,target,mat,hashcode,case):
    model=case['model']
    equal(case['day'],TARGETS[model][0],'state date')
    equal(case['ids'],state['ids'],'column label')
    equal(case['sha256'],hashcode,'matrix digest')
    current=positions if case['current']=='exact' else list(map(lambda x:Q(float(x)),positions))
    equal(list(map(Q,case['current_weights'])),current,'current source')
    face,active=classify(current,target)
    equal(case['face'],face,'archival hypothesis')
    equal(case['active_total'],active,'active risky bound')
    check(len(current)==len(target) and all(t==0 or abs(t)<=Q(1,10**8) for t in target[16:]),
          'forced residual')
    check(case['status']=='HOLD','unproved status')
    center=list(map(Q,case['x']))
    beta=list(map(Q,case['beta']))
    lam=Q(case['lambda'])
    for j,k in enumerate(face):
        if k=='hold':
            check(abs(center[j]-current[j])<=RADIUS,'hold center')
        elif k=='zero':
            check(abs(center[j])<=RADIUS,'zero center')
    focus=state['ids'].index(TARGETS[model][-1])
    classes=[k.removeprefix('upper_') for k in face]
    top=[i for i,k in enumerate(face) if k.startswith('upper_')]
    result=inclusion(mat,current,classes,top,active,center,lam,beta,focus,case)
    result['hold_slack_lower']={state['ids'][int(i)]:v for i,v in result['hold_slack_lower'].items()}
    equal(set(case['margin']),set(result['hold_slack_lower']),'held keys')
    check(all(Q(x)>0 for x in case['margin'].values()),'positive published margins')
    return result


def challenges(states,matrices,cases):
    rejected=[]
    def reject(topic,fn):
        try:
            fn()
        except ValueError:
            rejected.append(topic)
        else:
            raise ValueError('mutation accepted '+topic)
    for model,s in states.items():
        p,t,lot=dated(model,s)
        z=deepcopy(s)
        z['periods'][-1][-1]=TARGETS[model][0]
        reject(model+'-future-period',lambda:dated(model,z))
        z=deepcopy(s)
        z['training']=TARGETS[model][0]
        reject(model+'-future-training',lambda:dated(model,z))
        z=deepcopy(s)
        for row in z['records']:
            if row['security_id']==TARGETS[model][-1]:
                row['mark_price_usd']=str(Q(row['mark_price_usd'])+Q(1,100))
        reject(model+'-mark-plus-cent',lambda:dated(model,z))
        case=cases[model,'separate','exact']
        mat,h=matrices[model,'separate']
        reject(model+'-changed-rounding',lambda:check_case(s,p,t,*matrices[model,'once'],case))
        z=deepcopy(case)
        z['face'][s['ids'].index(TARGETS[model][-1])]='sell'
        reject(model+'-hold-as-sale',lambda:check_case(s,p,t,mat,h,z))
        z=deepcopy(case)
        z['beta'][z['face'].index('upper_buy')]='-1'
        reject(model+'-cap-sign',lambda:check_case(s,p,t,mat,h,z))
        z=deepcopy(case)
        z['margin'][TARGETS[model][-1]]='1'
        reject(model+'-inflated-margin',lambda:check_case(s,p,t,mat,h,z))
        if len(p)>16:
            reject(model+'-missing-exit',lambda:check_case(s,p[:-1],t,mat,h,case))
            z=p[:-1]+[Q()]
            # Keep the authoritative candidate, bypass input provenance here
            # and directly test what omitting a forced sale does to KKT.
            classes=[group.removeprefix('upper_') for group in case['face']]
            top=[i for i,group in enumerate(case['face']) if group.startswith('upper_')]
            def omitted():
                return inclusion(mat,z,classes,top,case['active_total'],list(map(Q,case['x'])),
                    Q(case['lambda']),list(map(Q,case['beta'])),s['ids'].index(TARGETS[model][-1]),case)
            reject(model+'-exit-omitted-from-turnover',omitted)
    return rejected


def controls_and_logs(directory,rows):
    pins=read((directory/'outputs.json').read_bytes())
    all_files={'journal.jsonl','results.json','controls.json'}|{
        'matrices/'+k+'_'+v+'.csv' for k in TARGETS for v in ('separate','once')}
    equal(set(pins),all_files,'output files')
    for f,h in pins.items():
        checkedfile(directory/f,h)
    events=[read(line) for line in (directory/'journal.jsonl').read_bytes().splitlines()]
    steps=[(r['model'],r['rounding'],r['current'],r['status'])
           for r in events if r['stage']=='certificate']
    equal(steps,[(r['model'],r['rounding'],r['current'],r['status']) for r in rows],'journal')
    equal(events[-1],dict(stage='stop',states=2,cases=8,trading_calls=0,optimizer_calls=0,holds=8),'stop')
    samples=read((directory/'controls.json').read_bytes())
    equal(len(samples['causality']),6,'causal tests')
    z=samples['synthetic']
    for case in ('equal','strict_sale'):
        r=z[case]
        c,target=Q(r['c']),Q(r['x'])
        rs=list(map(Q,r['returns']))
        check(len(set(rs))==2,'strict negative curvature')
        def deriv(x,s):
            gross=[1-F*abs(x-c)+t*x for t in rs]
            check(min(gross)>0,'test log domain')
            return sum((t-F*s)/g for t,g in zip(rs,gross,strict=True))/len(rs)
        equal(deriv(target,-1),0,'test optimum')
        equal(deriv(c,-1),Q(r['left']),'left derivative')
        equal(deriv(c,1),Q(r['right']),'right derivative')
        equal(c-target,Q(1,10**20) if case=='strict_sale' else Q(),'near sale distance')
        equal(r['lots'],int(100*target),'near sale floor')
    for k,s in [('cap_buy',1),('cap_sell',-1),('cap_hold',0)]:
        row=z[k]
        c,x=Q(row['current']),Q(row['x'])
        turn=abs(x-c)+Q(1,5)
        gross=1-F*turn+Q(3,100)*x
        equal(x,A*(1-F*turn),'test upper equality')
        beta,h=Q(row['beta']),Q(row['h'])
        equal(h,F*(1/gross+A*beta),'upper fee')
        equal(Q(3,100)/gross-beta,h*s,'upper residual')
        check(beta>0 and gross>0,'upper sign')
    equal(z['straddling'],'UNKNOWN','unproven straddling')
    return {'files':len(all_files),'journal_entries':len(events),'author_controls':True}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=HERE.parent)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    base=args.base
    directory=base/'S09_M3'
    states,pins=sources(base)
    output={'engine_calls':0,'optimizer_calls':0,'source_files_checked':30,'rank_modulus':2147483647,
            'core_inputs':pins,'causal_invariance':True,'interpolations':{},'lots':{},
            'synthetic':synthetic(),'cases':[]}
    data=(directory/'results.json').read_bytes()
    output['results_sha256']=digest(data)
    records=read(data)
    equal([r['model'] for r in records['states']],list(TARGETS),'state keys')
    saved={r['model']:r for r in records['states']}
    rows=records['cases']
    output['artifacts']=controls_and_logs(directory,rows)
    cases={(r['model'],r['rounding'],r['current']):r for r in rows}
    keys=[(m,r,c) for m in TARGETS for r in ('separate','once') for c in ('exact','binary64')]
    equal(len(rows),8,'budget')
    equal(set(cases),set(keys),'case keys')
    matrices={}
    for model,state in states.items():
        positions,target,lot=dated(model,state)
        published_state(model,state,lot,saved[model])
        output['lots'][model]=lot
        for rounding in ['separate','once']:
            mat=make_matrix(state,rounding=='once')
            name=model+'_'+rounding
            serialized=(directory/'matrices'/(name+'.csv')).read_bytes()
            h=check_matrix(state,mat,serialized)
            matrices[model,rounding]=(mat,h)
            output['interpolations'][name]=dict(rank_with_constant=rank_modulo(mat),sha256=h,
                                                csv_sha256=digest(serialized))
            for current in ['exact','binary64']:
                cert=cases[model,rounding,current]
                result=check_case(state,positions,target,mat,h,cert)
                output['cases'].append(dict(model=model,current=current,rounding=rounding,**result))
    output['rejected']=challenges(states,matrices,cases)
    raw=(json.dumps(output,indent=2,sort_keys=True)+'\n').encode()
    if args.out:
        args.out.write_bytes(raw)
    else:
        equal((directory/'review.json').read_bytes(),raw,'independent output')
    print('PASS 8 checks, %d mutations, zero solver/engine calls, SHA256 %s'%
          (len(output['rejected']),digest(raw)))


if __name__=='__main__':
    main()
