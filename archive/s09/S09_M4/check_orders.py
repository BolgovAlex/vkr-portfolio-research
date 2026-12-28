"""M4 independent audit of exact lot cells, saved states and cash-limited orders.

Reads only the published fixed inputs and certificates. No portfolio imports,
optimization, executions or state transition. Python standard library.
"""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from fractions import Fraction as Q
from hashlib import sha256
import csv
import io
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOP = 'research/mop_dynamic_policy/'
N2 = MOP+'lot_boundary_n2/package/'
R17 = 'research/hq_reviews/r17/'
BRANCHES = {'H':'historical_standard','B':'boosted_standard'}
ORDER = [('H','2020-01-31'), ('B','2020-04-30')]
PROOFS = {(a,b) for a in ('separate','once') for b in ('exact','binary64')}
FEE = Q(3,10000)
CENT = D('0.01')


def require(ok, label):
    if not ok:
        raise ValueError(label)


def equal(x, y, label):
    if x != y:
        raise ValueError(f'{label}: {str(x)[:120]} != {str(y)[:120]}')


def integer(text):
    q = Q(text)
    require(q.denominator == 1, 'nonintegral quantity')
    return int(q)


def decimal(q):
    q = Q(q)
    result = D(q.numerator)/D(q.denominator)
    equal(Q(result), q, 'inexact money')
    return result


def usd(q):
    return format(decimal(q),'f')


def one(items, label):
    items = list(items)
    equal(len(items), 1, label)
    return items[0]


def index(rows, columns, keep=lambda r:True):
    result = {}
    for r in rows:
        if keep(r):
            key = tuple(r[k] for k in columns)
            require(key not in result, 'duplicate key '+str(key))
            result[key] = r
    return result


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))


def unique(items):
    result = dict(items)
    equal(len(result),len(items),'duplicate JSON key')
    return result


def parse(data):
    return json.loads(data,object_pairs_hook=unique)


def quote(p, n):
    # The integer grid is cents, not one-cent price movements in the signal.
    if n > 0:
        return Q((105*p)//1,100)
    if n < 0:
        return Q(-((-95*p)//1),100)
    return None


def reserve(signed, prices):
    return (1+FEE)*sum((n*quote(prices[k],n) for k,n in signed.items() if n>0),Q())


def batch(target, held, prices, available):
    # None means explicitly unproved, even when other lines are certified.
    equal(set(target),set(prices),'package coverage')
    if any(n is None for n in target.values()):
        return None
    require(all(type(n) is int and n>=0 for n in target.values()), 'integer target')
    require(available>=0 and all(p>0 for p in prices.values()),'opening state')
    raw={k:t-held.get(k,0) for k,t in target.items()}
    cost=reserve(raw,prices)
    scale=min(Q(1),available/cost) if cost else Q(1)
    sent={k:(n*scale)//1 if n>0 else n for k,n in raw.items()}
    after=reserve(sent,prices)
    require(after<=available,'spending unsettled proceeds')
    for k,n in sent.items():
        require(n>=-held.get(k,0) and (n==raw[k] if n<0 else n<=raw[k]),'short or scaled sale')
    # Also reconstruct the Decimal(40) archive convention. No sale proceeds,
    # claims or unsettled cash may enter the funding ratio.
    with localcontext() as ctx:
        ctx.prec=40
        limits={}
        for k,n in raw.items():
            if not n:
                continue
            lim=(decimal(prices[k])*D('1.05' if n>0 else '0.95')).quantize(
                CENT,rounding=ROUND_FLOOR if n>0 else ROUND_CEILING)
            equal(Q(lim),quote(prices[k],n),'cent rule')
            limits[k]=lim
        fee=D('1.0003')
        start=sum((n*limits[k]*fee for k,n in raw.items() if n>0),D(0))
        equal(Q(start),cost,'cash before scaling')
        decimal_scale=min(D(1),decimal(available)/start) if start else D(1)
        for k,n in raw.items():
            equal(int(n*decimal_scale) if n>0 else n,sent[k],'cash cutoff at integer')
    lines=[(k,n,Q(limits[k])) for k,n in sorted(sent.items(),key=lambda z:(z[1]>0,z[0])) if n]
    return dict(raw=raw, sent=sent, before=cost, after=after, scale=scale,
                archive_scale=decimal_scale, lines=lines)


def cell(segments, shares, price, nav):
    """[(lo,hi,hold)] for four explicitly ordered cases, or None for a missing proof."""
    if len(segments)!=4 or any(seg is None for seg in segments):
        return None
    lower=[]
    upper=[]
    for (lo,hi,hold),kind in zip(segments,('exact','binary64')*2,strict=True):
        require(0<=lo<=hi,'weight bounds')
        if hold:
            require(shares>0,'empty holding')
            c=price*shares/nav
            expected=c if kind=='exact' else Q(float(c))
            require(lo<=expected<=hi,'current kink outside enclosure')
            lo=hi=expected
        lower.append(nav*lo/price)
        upper.append(nav*hi/price)
    if all(v[-1] for v in segments):
        return shares
    m=min(lower)//1
    return m if max(upper)<m+1 else None


def representation(shares,price,nav):
    money=shares*price/nav
    ratio=Q(float(money))
    with localcontext() as ctx:
        ctx.prec=40
        text=D(str(float(money)))
        by_text=int(decimal(nav)*text/decimal(price))
    return dict(money=money,binary=ratio,text=Q(text),cash_delta=int(nav*money/price)-shares,
                binary_delta=int(nav*ratio/price)-shares,text_delta=by_text-shares)


def synthetic():
    # One share at one dollar; the nearest representable binary number is below
    # one-thirtieth. A 4/4 kink proof is sufficient for direct transfer.
    c=Q(1,30)
    e=Q(float(c))
    require(e<c,'synthetic rounding direction')
    x=[(c,c,True),(e,e,True)]*2
    equal(cell(x,1,1,Q(30)),1,'spurious sale prevented')
    equal((e*30)//1,0,'spurious binary floor')
    diff=x[:3]+[(e,e,False)]
    equal(cell(diff,1,1,Q(30)),None,'three of four cannot force hold')
    equal(cell([(c,c,False)]*4,1,1,Q(30)),1,'left endpoint closed')
    equal(cell([(e,c,False)]*4,1,1,Q(30)),None,'right endpoint open')
    # A two-point distribution makes the optimum strictly below c by any
    # prescribed rational delta in (0,c), not a spurious one-share sale.
    # Use an exactly representable current position for the second probe.
    # This is an analytical law with no interpolation or market observations.
    c=Q(1,16)
    equal(Q(float(c)),c,'exact binary choice')
    a=Q(1,10)
    A=1-FEE*c
    examples=[]
    for delta in (Q(), Q(1,10**20), Q(1,10**60)):
        t=c-delta
        b=a*A/(A+2*a*t)
        returns=(-FEE+a,-FEE-b)
        def derivative(x,s):
            gross=[1-FEE*abs(x-c)+r*x for r in returns]
            require(min(gross)>0,'log domain')
            return sum((r-s*FEE)/g for r,g in zip(returns,gross))/2
        equal(derivative(t,-1),0,'rational sell root')
        require(derivative(c,1)<0 and (derivative(c,-1)<0)==bool(delta),'strict side')
        require(t<Q(1,10)*(1-FEE*delta),'interior risk limits')
        if delta:
            equal(cell([(t,t,False)]*4,1,1,Q(16)),0,'valid sale preserved')
        examples.append(dict(delta=str(delta),root=str(t),left_at_c=str(derivative(c,-1)),
                             right_at_c=str(derivative(c,1)),units=int(16*t)))
    require(batch({'a':0,'b':None},{'a':1},{'a':Q(10),'b':Q(1)},Q(100)) is None,'partial submission')
    cash=batch({'a':0,'b':1},{'a':1},{'a':Q(100),'b':Q(1)},Q('1.05'))
    equal(cash['sent'],{'a':-1,'b':0},'sale cannot fund buy, commission matters')
    return dict(false_sale_prevented=True,false_sale_current='1/30',strict_sale_current='1/16',
                three_of_four='UNKNOWN',partial_package='STOP',
                no_sale_financing=True,strict_sale=examples)


def inputs(base):
    manifest=(base/'S09_M4/inputs.json').read_bytes()
    equal(sha256(manifest).hexdigest(),'8469ff54c2e5e97e45cc94d6314f87718b73717392e918b84e2622ae51d36f46','input manifest')
    pins=parse(manifest)
    equal(pins['HQ'],'a7544aed6d6a698286250bd105d0628d1f9bab8d','R17')
    for path,h in pins['files'].items():
        equal(sha256((base/path).read_bytes()).hexdigest(),h,'input '+path)
    def data(key):
        require(key in pins['files'],'unpinned '+key)
        return (base/key).read_bytes()
    def table(key):
        return csv_rows(data(key))
    def kelly(r):
        return r['model'] in BRANCHES
    def saved(r):
        return kelly(r) and r['rule']=='archive'
    groups=('model','signal')
    keys=groups+('security_id',)
    base_books=parse(data(MOP+'nominal_backtest/result.json'))['branches']
    ranks=parse(data(MOP+'monthly_rank_tape/result.json'))['signals']
    decisions=index(table(N2+'decisions.csv'),groups,kelly)
    equal(len(decisions),24,'state count')
    days=sorted(d for m,d in decisions if m=='H')
    equal(days,sorted(d for m,d in decisions if m=='B'),'paired calendar')
    equal((len(days),days[0],days[-1]),(12,'2019-12-31','2020-11-30'),'calendar')
    order=ORDER+[(m,d) for d in days for m in BRANCHES if (m,d) not in ORDER]
    archive=index(table(R17+'packets.csv'),keys,saved)
    cuts=index(table(N2+'intervals.csv'),keys+('direction',),kelly)
    equal(set(cuts),{k+(side,) for k in archive for side in ('up','down')},'N2 coverage')
    limits=index(table(R17+'limits.csv'),groups+('scenario',),saved)
    equal(set(limits),{k+(tag,) for k in order for tag in
                       ('start','target','full_mark','box_mark','full_limit','box_limit')},'cash coverage')
    prior_raw=data('research/hq_reviews/r15/lots.csv')
    equal(prior_raw,data(N2+'hq_lots.csv'),'R15 lot table')
    models={v:k for k,v in BRANCHES.items()}
    prior_rows=[dict(r,model=models[r['series']]) for r in csv_rows(prior_raw) if r['series'] in models]
    prior=index(prior_rows,keys)
    require(set(prior)<=set(archive),'R15 key')
    equal(Counter(m for m,d,k in prior),Counter(H=38,B=4),'R15 counts')
    equal(Counter(m for m,d,k in archive),Counter(H=229,B=211),'R17 counts')
    states={}
    for model,day in order:
        branch=base_books[BRANCHES[model]]
        equal(sorted(branch['signals']),days,'calendar of branch')
        key=(model,day)
        saved_state=branch['signals'][day]
        mark=one((x for x in branch['daily'] if x['date']==day),'day')
        ref=one((row for row in branch['submitted'] if row[0]==day),'submission')[2]
        equal(ref,saved_state['full_local_orders'],'local archive')
        names=ranks[day]['ids']
        symbols=dict(zip(names,ranks[day]['tickers'],strict=True))
        equal(len(symbols),16,'rank support')
        stock={k:integer(n) for k,n in saved_state['positions'].items()}
        require(all(n>0 for n in stock.values()),'positive positions')
        universe=names+sorted(set(stock)-set(names))
        equal(set(universe),set(saved_state['targets']),'archive target keys')
        equal(set(universe),{k for m,d,k in archive if (m,d)==key},'R17 keys')
        info=decisions[key]
        for field,column in [('nav_usd','nav_usd'),('settled_cash_usd','cash_usd'),
                             ('unsettled_sales_usd','unsettled_usd'),('dividend_receivables_usd','receivables_usd')]:
            equal(Q(mark[field]),Q(saved_state[field]),field)
            equal(Q(mark[field]),Q(info[column]),'N2 '+column)
        nav=Q(mark['nav_usd'])
        available=Q(mark['settled_cash_usd'])
        prices={}
        targets={}
        weights={}
        for k in universe:
            idx=key+(k,)
            row=archive[idx]
            n=stock.get(k,0)
            p=prices[k]=Q(row['mark'])
            require(p>0 and integer(row['held'])==n,'R17 holding')
            w=weights[k]=Q(saved_state['targets'][k])
            exact=nav*w/p
            lots=targets[k]=exact//1
            with localcontext() as ctx:
                ctx.prec=40
                equal(int(decimal(nav)*D(saved_state['targets'][k])/decimal(p)),lots,'archive decimal')
            equal(lots-n,integer(row['raw']),'archive lot')
            for side in ('down','up'):
                cut=cuts[idx+(side,)]
                equal(cut['mark_source'],'held_close' if n else 'signal_reference','source')
                equal((integer(cut['held']),Q(cut['mark_price_usd']),Q(cut['saved_weight'])),
                      (n,p,w),'N2 baseline')
                equal((Q(cut['raw_target_shares_exact']),integer(cut['raw_target_lots']),
                       integer(cut['raw_signed_before'])),(exact,lots,lots-n),'N2 lot')
            if idx in prior:
                old=prior[idx]
                equal((Q(old['price_usd']),integer(old['held']),Q(old['target_shares_minus_held'])),
                      (p,n,exact-n),'R15 position')
        equity=sum((n*prices[k] for k,n in stock.items()),Q())
        equal(equity,Q(mark['marked_positions_usd']),'equity')
        equal(equity,Q(info['marked_equity_usd']),'N2 equity')
        equal(equity+available+Q(mark['unsettled_sales_usd'])+Q(mark['dividend_receivables_usd']),nav,'NAV')
        actual=batch(targets,stock,prices,available)
        equal(actual['lines'],[(k,integer(n),Q(p)) for k,n,p in ref],'archived order and limits')
        equal(len(ref),integer(info['baseline_submitted_rows']),'N2 order count')
        equal((actual['before'],actual['after'],Q(actual['archive_scale'])),
              (Q(info['buy_reserve_before_scaling_usd']),Q(info['submitted_buy_reserve_usd']),Q(info['buy_scale'])),
              'N2 cash')
        for q,record in limits.items():
            if q[:2]==key:
                equal(tuple(Q(record[x]) for x in ('nav_usd','cash_usd','raw_reserve_usd','sent_reserve_usd')),
                      (nav,available,actual['before'],actual['after']),'R17 reserves')
        for k,n in actual['sent'].items():
            idx=key+(k,)
            row=archive[idx]
            equal(integer(row['sent']),n,'R17 signed')
            equal(Q(row['limit']) if row['limit'] else None,quote(prices[k],n),'R17 limit')
            for side in ('down','up'):
                cut=cuts[idx+(side,)]
                equal(integer(cut['submitted_signed_before']),n,'N2 signed')
                equal(Q(cut['reserve_before_usd']),actual['before'],'N2 reserve')
                equal(Q(cut['buy_scale_before']),Q(actual['archive_scale']),'N2 scale')
            if idx in prior:
                equal(integer(prior[idx]['signed_order']),n,'R15 signed')
        states[key]=dict(nav=nav, available=available, universe=universe, symbols=symbols,
                         stock=stock, prices=prices, weights=weights, archive=actual,
                         near={k for k in universe if key+(k,) in prior})
    return states


def quantities(payload, state, model, day):
    cert=index(payload['cases'],('rounding','current'))
    equal(set(cert),PROOFS,'four modes')
    keys=state['universe']
    held,prices,nav=state['stock'],state['prices'],state['nav']
    record=payload['state']
    equal((record['model'],record['day'],record['ids']+record['outside']),(model,day,keys),'certificate binding')
    equal((Q(record['nav_usd']),Q(record['available_usd'])),(nav,state['available']),'certificate funding')
    equal(set(record['positions']),set(keys),'certificate names')
    for k in keys:
        v=record['positions'][k]
        equal((Q(v['price']),integer(v['held']),Q(v['archived_weight'])),
              (prices[k],held.get(k,0),state['weights'][k]),'certificate holdings')
    money=[prices[k]*held.get(k,0)/nav for k in keys]
    binary=[Q(float(v)) for v in money]
    segments=defaultdict(list)
    face=None
    for rounding,kind in sorted(cert,key=lambda pair:(pair[0],pair[1]=='binary64')):
        row=cert[(rounding,kind)]
        equal((row['model'],row['day'],row['ids']),(model,day,keys[:16]),'mode binding')
        if row['status']=='UNKNOWN':
            require(row.get('first_unproved'),'undocumented stop')
            for k in keys:
                segments[k].append(None)
            continue
        equal(row['status'],'PASS','certificate status')
        if face is None:
            face=row['face']
        equal(row['face'],face,'single face hypothesis')
        equal((len(face),len(row['x_bounds'])),(16,16),'bounds')
        c=money if kind=='exact' else binary
        equal([Q(v) for v in row['current_weights']],c,'current representation')
        for i,k in enumerate(keys):
            if i>=16:
                require(c[i]>0,'omitted forced exit')
                segments[k].append((Q(0),Q(0),False))
                continue
            cls=face[i]
            lo,hi=map(Q,row['x_bounds'][i])
            require(0<=lo<=hi<=Q(1,10),'lot interval')
            if cls=='hold':
                require(c[i]>0 and lo<=c[i]<=hi and Q(row['margin'][k])>0,'unproved hold')
            elif cls=='zero':
                equal((lo,hi),(0,0),'zero')
            elif cls in ('buy','upper_buy'):
                require(c[i]<lo,'buy boundary')
            elif cls in ('sell','upper_sell'):
                require(hi<c[i] and lo>0,'sell boundary')
            else:
                raise ValueError('unknown direction')
            segments[k].append((lo,hi,cls=='hold'))
    qty={}
    labels={}
    for i,k in enumerate(keys):
        n=held.get(k,0)
        data=segments[k]
        amount=cell(data,n,prices[k],nav)
        direction='exit' if i>=16 else (face[i] if face else '')
        if any(s is None for s in data):
            direction=cls='UNKNOWN'
        elif i>=16:
            cls='EXIT'
        elif direction=='hold':
            cls='HOLD'
        elif direction=='zero':
            cls='LIQUIDATE' if n else 'ZERO'
        else:
            cls=direction.split('_')[-1].upper()
        rule='UNKNOWN' if amount is None else ('HOLD' if cls=='HOLD' else 'CELL')
        labels[k]=(direction,cls,rule)
        qty[k]=amount
    return qty,labels


def check_state(model,day,state,pack,lines,payload):
    names=state['universe']
    held=state['stock']
    near=state['near']
    old=state['archive']
    nav,available=state['nav'],state['available']
    prices=state['prices']
    qty,labels=quantities(payload,state,model,day)
    proposed=batch(qty,held,prices,available)
    ok=proposed is not None
    status='PASS' if ok else 'UNKNOWN'
    equal(pack['status'],status,'package proof')
    equal((Q(pack['nav']),Q(pack['cash'])),(nav,available),'package dollars')
    equal((Q(pack['archive_reserve']),Q(pack['archive_sent_reserve']),integer(pack['archive_lines'])),
          (old['before'],old['after'],len(old['lines'])),'saved reserve and lines')
    equal((Q(pack['archive_scale']),Q(pack['archive_remaining'])),
          (Q(old['archive_scale']),available-old['after']),'archive cash after holdback')
    if ok:
        equal(pack['unresolved'],'','resolved keys')
        equal((Q(pack['control_scale']),Q(pack['control_remaining']),integer(pack['changed_raw'])),
              (Q(proposed['archive_scale']),available-proposed['after'],
               sum(old['raw'][k]!=proposed['raw'][k] for k in names)),'control cash after holdback')
        count=sum(old['sent'][k]!=proposed['sent'][k] for k in names)
        equal((Q(pack['control_reserve']),Q(pack['control_sent_reserve']),integer(pack['control_lines']),
               integer(pack['changed_sent'])),(proposed['before'],proposed['after'],len(proposed['lines']),count),
              'control reserve and lines')
    else:
        equal(set(pack['unresolved'].split('|')),{k for k in names if qty[k] is None},'unknown keys')
        for col in ('control_scale','control_remaining','changed_raw','control_reserve','control_sent_reserve','control_lines','changed_sent'):
            equal(pack[col],'','unknown package must stay empty')
    details=[]
    slacks=[]
    for i,k in enumerate(names):
        v=lines[(model,day,k)]
        n=held.get(k,0)
        p=prices[k]
        equal((integer(v['held']),Q(v['price']),int(v['near_r15'])),(n,p,int(k in near)),'key')
        equal(v['ticker'],state['symbols'].get(k,''),'ticker')
        direction,cls,rule=labels[k]
        equal((v['face'],v['classification'],v['rule']),(direction,cls,rule),'classification')
        sent=old['sent'][k]
        equal((integer(v['archive_raw']),integer(v['archive_sent'])),(old['raw'][k],sent),'saved quantities')
        equal(Q(v['archive_limit']) if v['archive_limit'] else None,quote(p,sent),'saved limit')
        flds=('exact_delta','binary_ratio_delta','binary_text_delta')
        reps=None
        if n>0:
            reps=representation(n,p,nav)
            equal(tuple(integer(v[b]) for b in flds),
                  tuple(reps[b] for b in ('cash_delta','binary_delta','text_delta')),'money, double, text')
        else:
            equal([v[b] for b in flds],['']*3,'not held')
        if qty[k] is None:
            equal((v['quantity'],v['control_raw']),('',''),'no inferred lot')
        else:
            equal((integer(v['quantity']),integer(v['control_raw'])),(qty[k],qty[k]-n),'new quantity')
        if ok:
            control=proposed['sent'][k]
            equal(integer(v['control_sent']),control,'control cash cutoff')
            equal(Q(v['control_limit']) if v['control_limit'] else None,quote(p,control),'control limit')
        else:
            equal((v['control_sent'],v['control_limit']),('',''),'no partial packet')
            control=None
        interval=None
        equal(Q(v['archived_shares']),nav*state['weights'][k]/p,'archive unrounded')
        equal(v['reason'],('uncertified_system' if cls=='UNKNOWN' else 'integer_boundary')
              if qty[k] is None else '','decision reason')
        windows=[]
        margins=[]
        for row in payload['cases']:
            col=('sep' if row['rounding']=='separate' else 'once')+'_'+(
                'binary' if row['current']=='binary64' else 'exact')+'_lots'
            if row['status']!='PASS':
                equal(v[col],'','unknown case quantity')
                continue
            if i>=16:
                a=b=Q()
            elif row['face'][i]=='hold':
                a=b=Q(n) if row['current']=='exact' else reps['binary']*nav/p
                margins.append(Q(row['margin'][k]))
            else:
                a,b=(Q(t)*nav/p for t in row['x_bounds'][i])
            windows.append((a,b))
            equal(v[col],str(a//1) if a//1==b//1 else '','individual lot cell')
        equal(Q(v['margin_min']) if v['margin_min'] else None,min(margins) if rule=='HOLD' else None,'min margin')
        if len(windows)==4:
            lo=min(a for a,b in windows)
            hi=max(b for a,b in windows)
            equal((Q(v['shares_lower']),Q(v['shares_upper'])),(lo,hi),'four-case envelope')
            if cls in ('BUY','SELL'):
                interval=[str(lo),str(hi)]
                if qty[k] is not None:
                    slacks.append((min(lo-qty[k],qty[k]+1-hi),k,qty[k]))
        else:
            equal((v['shares_lower'],v['shares_upper']),('',''),'no envelope')
        details.append(dict(id=k,symbol=state['symbols'].get(k,''),held=n,cls=cls,rule=rule,near=k in near,
                            target_shares_interval=interval,archive_raw=old['raw'][k],archive=sent,control=control,
                            control_raw=None if qty[k] is None else qty[k]-n,
                            binary=reps['binary_delta'] if n else None,text=reps['text_delta'] if n else None))
    digest=None
    if ok:
        canonical=[[k,n,usd(p)] for k,n,p in proposed['lines']]
        digest=sha256(json.dumps(canonical,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    closest=None
    if slacks:
        slack,sec,lots=min(slacks)
        closest=dict(id=sec,symbol=state['symbols'][sec],lots=lots,slack_shares=str(slack))
    result=dict(model=model,signal=day,closest_moving_lot=closest,keys=len(names),status=status,archive_lines=len(old['lines']),
                archive_scaled=old['scale']<1,archive_reserve_usd=usd(old['before']),
                archive_sent_reserve_usd=usd(old['after']),archive_spare_usd=usd(available-old['after']),
                control_lines=len(proposed['lines']) if ok else None,
                control_scaled=proposed['scale']<1 if ok else None,
                control_reserve_usd=usd(proposed['before']) if ok else None,
                control_sent_reserve_usd=usd(proposed['after']) if ok else None,
                control_spare_usd=usd(available-proposed['after']) if ok else None,
                control_order_sha256=digest,unchanged_after_cutoff=bool(ok and old['lines']==proposed['lines']) if ok else None,
                changed=[r for r in details if r['control']!=r['archive']] if ok else None,
                outside_queue=[r for r in details if r['cls']=='HOLD' and not r['near']])
    return result,details


def summarize(books,details):
    strict=[r for r in details if r['cls']=='HOLD']
    eligible=[r for r in details if r['control'] is not None]
    passed=[r for r in books if r['status']=='PASS']
    candidates=[b for b in passed if b['closest_moving_lot'] is not None]
    closest=None
    if candidates:
        selected=min(candidates,key=lambda b:Q(b['closest_moving_lot']['slack_shares']))
        closest=dict(signal=selected['signal'],**selected['closest_moving_lot'])
    return dict(closest_moving_lot=closest,states=len(books),complete=len(passed),keys=len(details),held=sum(r['held']>0 for r in details),
                classification=dict(Counter(r['cls'] for r in details)),rule=dict(Counter(r['rule'] for r in details)),
                queue=sum(r['near'] for r in details),strict_in_queue=sum(r['near'] for r in strict),
                strict_outside_queue=sum(not r['near'] for r in strict),
                strict_binary_sales=sum(r['binary']<0 for r in strict),
                strict_string_sales=sum(r['text']<0 for r in strict),
                strict_archive_sales=sum(r['archive']<0 for r in strict),
                strict_archive_sales_outside=sum(r['archive']<0 and not r['near'] for r in strict),
                archive_lines=sum(r['archive_lines'] for r in books),
                archive_scaled=sum(r['archive_scaled'] for r in books),
                archive_min_spare_usd=usd(min(Q(r['archive_spare_usd']) for r in books)),
                eligible_keys=len(eligible),archive_eligible_lines=sum(r['archive_lines'] for r in passed),
                control_eligible_lines=sum(r['control_lines'] for r in passed),
                control_scaled=sum(r['control_scaled'] for r in passed),
                control_min_spare_usd=usd(min(Q(r['control_spare_usd']) for r in passed)) if passed else None,
                changed_states=sum(not r['unchanged_after_cutoff'] for r in passed),
                changed_raw=sum(r['archive_raw']!=r['control_raw'] for r in eligible),
                changed_sent=sum(r['archive']!=r['control'] for r in eligible),
                changes_on_non_holds=sum(r['archive']!=r['control'] and r['cls']!='HOLD' for r in eligible))


def challenges(model,day,state,pack,lines,payload):
    # Mutations only affect copies of published M4 evidence or checker inputs.
    from copy import deepcopy
    out=[]
    def reject(topic,callback):
        try:
            callback()
        except ValueError as exc:
            out.append({'name':topic,'reason':str(exc).split(':')[0]})
        else:
            raise ValueError('accepted '+topic)
    k=next(k for k in state['universe'] if state['archive']['sent'][k]!=0)
    line=lines[model,day,k]
    for topic,field,value in [
            ('wrong-price','price',str(Q(line['price'])+Q(1,100))),
            ('missing-archive-order','archive_sent','0'),
            ('wrong-limit','archive_limit',str(Q(line['archive_limit'])+Q(1,100))),
            ('queue-flip','near_r15',str(1-int(line['near_r15'])))]:
        bad={**lines,(model,day,k):{**line,field:value}}
        reject(topic,lambda:check_state(model,day,state,pack,bad,payload))
    for topic,field,value in [('unsettled-money','cash',str(Q(pack['cash'])+1)),
                              ('missing-reserve','archive_reserve','0')]:
        bad={**pack,field:value}
        reject(topic,lambda:check_state(model,day,state,bad,lines,payload))
    short=dict(payload,cases=payload['cases'][:-1])
    reject('three-cases',lambda:quantities(short,state,model,day))
    if pack['status']=='PASS':
        focus={'H':'CUSIP.713448108','B':'CUSIP.92343V104'}[model]
        equal(lines[model,day,focus]['classification'],'HOLD','M3 held')
        bad={**lines,(model,day,focus):{**lines[model,day,focus],'control_sent':'-1'}}
        reject('false-sale',lambda:check_state(model,day,state,pack,bad,payload))
        malformed=deepcopy(payload)
        malformed['cases'][0]['margin'][focus]='0'
        reject('one-of-four-zero-slack',lambda:quantities(malformed,state,model,day))
        malformed['cases'][0]['margin'][focus]=str(-Q(1,10**60))
        reject('one-of-four-negative-slack',lambda:quantities(malformed,state,model,day))
        altered={**lines,(model,day,focus):{**lines[model,day,focus],'margin_min':'1'}}
        reject('published-false-margin',lambda:check_state(model,day,state,pack,altered,payload))
        badproof=deepcopy(payload)
        badproof['cases'][0].update(status='UNKNOWN',first_unproved='synthetic')
        q,_=quantities(badproof,state,model,day)
        require(batch(q,state['stock'],state['prices'],state['available']) is None,'unproved packet')
        reject('unknown-as-known',lambda:check_state(model,day,state,pack,lines,badproof))
    return out


def audit(base):
    states=inputs(base)
    folder=base/'S09_M4'
    lots=(folder/'lots.csv').read_bytes()
    packets=(folder/'packets.csv').read_bytes()
    lines=index(csv_rows(lots),('model','signal','security_id'))
    summary=index(csv_rows(packets),('model','signal'))
    equal(set(lines),{(m,d,k) for (m,d),s in states.items() for k in s['universe']},'440 keys')
    equal(set(summary),set(states),'24 packets')
    saved={}
    receipts={}
    books=[]
    positions=defaultdict(list)
    tests={}
    for (model,day),state in states.items():
        name=model+'_'+day+'.json'
        data=(folder/'certificates'/name).read_bytes()
        receipts[name]=sha256(data).hexdigest()
        payload=parse(data)
        key=(model,day)
        result,details=check_state(model,day,state,summary[key],lines,payload)
        books.append(result)
        positions[model].extend(details)
        if key in ORDER:
            saved[key]=payload
    for model,day in ORDER:
        key=(model,day)
        tests[model]=challenges(model,day,states[key],summary[key],lines,saved[key])
    # A previous control order must never feed a later source record. No
    # execution or position update is modeled, even in this mutation test.
    anchors=[]
    for m,signal,day,k in [('H','2019-12-31','2020-01-31','CUSIP.337932107'),
                            ('H','2020-01-31','2020-02-28','CUSIP.713448108'),
                            ('B','2020-04-30','2020-05-29','CUSIP.92343V104')]:
        earlier=lines[(m,signal,k)]
        later=states[(m,day)]
        units=later['stock'][k]
        equal(units,integer(lines[(m,day,k)]['held']),'archived next state')
        anchors.append(dict(model=m,id=k,signal=signal,next_signal=day,next_archive_units=units,
                            earlier_archive_sent=integer(earlier['archive_sent']),
                            earlier_control_sent=integer(earlier['control_sent'])
                               if earlier['control_sent'] else None))
        changed=parse((folder/'certificates'/(m+'_'+day+'.json')).read_bytes())
        changed['state']['positions'][k]['held']=units+1
        try:
            quantities(changed,later,m,day)
        except ValueError as ex:
            equal(str(ex).split(':')[0],'certificate holdings','wrong rejection')
            anchors[-1]['one_share_carry']='rejected'
        else:
            raise ValueError('accepted changed later opening quantity')
    counts={m:summarize([b for b in books if b['model']==m],positions[m]) for m in BRANCHES}
    tables=cross_check(folder,states,lines,counts,books)
    return dict(trading_calls=0,optimizer_calls=0,certificate_rows_read=96,tables=tables,
                lots_sha256=sha256(lots).hexdigest(), packets_sha256=sha256(packets).hexdigest(),
                certificate_sha256=receipts,
                counts=counts,
                states=books,mutations=tests,opening_checks=anchors,synthetic=synthetic())


def cross_check(folder,states,lines,checks,books):
    expected={'lots.csv','packets.csv','summary.json','changes.csv','holds.csv','journal.jsonl','proofs.csv'}
    expected.update('certificates/'+m+'_'+d+'.json' for m,d in states)
    raw=(folder/'outputs.json').read_bytes()
    pins=parse(raw)
    equal(set(pins),expected,'complete public register')
    for f,h in pins.items():
        equal(sha256((folder/f).read_bytes()).hexdigest(),h,'published '+f)
    def table(name):
        return csv_rows((folder/name).read_bytes())
    original=list(lines.values())
    strict=[r for r in original if r['rule']=='HOLD']
    equal(table('holds.csv'),strict,'strict table')
    diff=[r for r in original if r['control_sent']!='' and
          (integer(r['control_sent'])!=integer(r['archive_sent']) or
           integer(r['control_raw'])!=integer(r['archive_raw']))]
    equal(table('changes.csv'),diff,'changed rows')
    proofs=table('proofs.csv')
    trace=[parse(row) for row in (folder/'journal.jsonl').read_bytes().splitlines()]
    equal(len(trace),145,'budget')
    equal(trace[-1],dict(step='stop',states=24,systems=96,keys=440,engine_calls=0,
                         optimizer_calls=0,training_calls=0,unverified_inputs=0),'last record')
    for j,key in enumerate(states):
        m,d=key
        records=trace[j*6:j*6+6]
        equal([r['step'] for r in records],['state']+['proof']*4+['packet'],'per-state journal')
        require(all((r['model'],r['signal'])==key for r in records),'dated journal')
        equal(records[0]['sha256'],pins['certificates/'+m+'_'+d+'.json'],'journal input hash')
        equal(records[-1]['status'],books[j]['status'],'journal status')
        equal(records[-1]['positions'],len(states[key]['universe']),'journal count')
        equal(records[-1]['holds'],sum((r['model'],r['signal'])==key for r in strict),'journal holds')
        if books[j]['changed'] is not None:
            equal(records[-1]['changes'],len(books[j]['changed']),'journal changed')
        ref=proofs[4*j:4*j+4]
        equal({(r['rounding'],r['current']) for r in ref},PROOFS,'proof combinations')
        equal([(r['model'],r['signal'],r['rounding'],r['current'],r['status']) for r in ref],
              [(m,d,r['rounding'],r['current'],r['status']) for r in records[1:-1]],'proof journal')
    equal(len(proofs),96,'proof count')
    report=parse((folder/'summary.json').read_bytes())
    equal(set(report),set(BRANCHES),'books')
    for m,stat in checks.items():
        group=[r for r in strict if r['model']==m]
        variants=[p for p in proofs if p['model']==m]
        near=[[r['signal'],r['security_id'],r['ticker']] for r in group if not int(r['near_r15'])]
        minus={col:sum(integer(r[col])==-1 for r in group) for col in
               ['exact_delta','binary_ratio_delta','binary_text_delta','archive_raw','archive_sent']}
        edge=stat['closest_moving_lot']
        close=dict(lower=edge['slack_shares'],ticker=edge['symbol'],security_id=edge['id'],
                   signal=edge['signal']) if edge else None
        weak=min(group,key=lambda r:Q(r['margin_min']),default=None)
        smallest=dict(signal=weak['signal'],security_id=weak['security_id'],
                      ticker=weak['ticker'],lower=weak['margin_min']) if weak else None
        by_class=Counter(r['classification'] for r in diff if r['model']==m and
                         integer(r['archive_sent'])!=integer(r['control_sent']))
        across=sum(Q(r['shares_lower'])//1!=Q(r['shares_upper'])//1 for r in group)
        common=dict(states=stat['states'],systems=len(variants),coordinates=stat['keys'],
            passed=sum(p['status']=='PASS' for p in variants),inactive=sum(p['active_total']=='False' for p in variants),
            dependent=sum(p['dependent_total']=='True' for p in variants),
            positive_before=stat['held'],classes=stat['classification'],rules=stat['rule'],near=stat['queue'],
            near_proven=stat['strict_in_queue'],holds_outside_queue=near,hold_minus_one=minus,
            hold_across_cells=across,smallest_hold=smallest,minimum_distance_in_trading_cell=close,
            complete_packets=stat['complete'],unknown_packets=stat['states']-stat['complete'],
            archive_lines=stat['archive_lines'],comparable_archive_lines=stat['archive_eligible_lines'],
            control_lines=stat['control_eligible_lines'],archive_binding=stat['archive_scaled'],
            control_binding=stat['control_scaled'],changed_raw=stat['changed_raw'],changed_sent=stat['changed_sent'],
            changed_sent_by_class=dict(by_class),changed_packets=stat['changed_states'],
            reserve_floor_usd=str(Q(stat['control_min_spare_usd'])) if stat['complete'] else None)
        equal(set(report[m]),set(common),'summary fields')
        for field,value in common.items():
            equal(report[m][field],value,'summary '+m+' '+field)
    return dict(blocks=len(books),rows=len(original),changes=len(diff),holds=len(strict),journal=len(trace),
                output_register_sha256=sha256(raw).hexdigest())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=HERE.parent)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    res=audit(args.base)
    blob=(json.dumps(res,indent=2,sort_keys=True,ensure_ascii=False)+'\n').encode()
    if args.out:
        args.out.write_bytes(blob)
    else:
        equal((args.base/'S09_M4/orders_review.json').read_bytes(),blob,'independent order evidence')
    print('PASS 24 saved states and 440 keys,',sum(map(len,res['mutations'].values()))+len(res['opening_checks']),
          'negative controls. SHA256',sha256(blob).hexdigest())
