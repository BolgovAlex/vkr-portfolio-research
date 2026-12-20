"""Read the two R16 slices. No engine, estimator or optimizer imports."""
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import struct

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MOP = 'research/mop_dynamic_policy/'
N2 = MOP+'lot_boundary_n2/package/'
LOCK = '868a35f40e144a8345757eeab2eddc1cc81c36bd2f9f41dd58380f69bdd1ab07'
F, U, V = Q(3,10000), Q(1,10), Q(4,5)
CASES = [('H','2020-01-31','historical_standard','history','PEP','CUSIP.713448108'),
         ('B','2020-04-30','boosted_standard','boosted_market','VZ','CUSIP.92343V104')]


def need(value, message):
    if not value:
        raise ValueError(message)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_bytes())


def rows(path):
    with (ROOT/path).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def verify():
    raw=(HERE/'inputs.json').read_bytes()
    need(sha(raw)==LOCK,'input manifest')
    pins=json.loads(raw)
    for p,h in pins['files'].items():
        need(sha((ROOT/p).read_bytes())==h,p)
    n2=read(MOP+'lot_boundary_n2/inputs.json')
    receipt=read(N2+'receipt.json')
    hq=read('research/hq_reviews/r16/inputs.json')
    need(hq['base']==n2['base']==pins['base'],'primary version')
    for p,h in pins['files'].items():
        if p in n2['base_inputs']:
            need(n2['base_inputs'][p]==h,'N2:'+p)
        if p in hq['files']:
            need(hq['files'][p]==h,'HQ:'+p)
        if p.startswith(N2) and p.endswith('.csv'):
            need(receipt['results_sha256'][Path(p).name]==h,'N2 output:'+p)
    need(pins['files'][N2+'hq_lots.csv']==pins['files']['research/hq_reviews/r15/lots.csv'],'lots')
    return pins


def select(book,forecast,ranks,model,day,method):
    need(book['method']=='kelly' and book['forecast']==method and book['order_policy']=='standard','branch')
    state=book['signals'][day]
    daily,=[e for e in book['daily'] if e['date']==day]
    rank,fc=ranks['signals'][day],forecast['signals'][day]
    names=rank['ids']
    need(names==fc['ids'] and len(names)==len(set(names))==len(rank['tickers'])==16,'order')
    need(fc['training_dates'][0]<=fc['training_dates'][1]<fc['last_train_exit']<day,'training dates')
    spans=rank['complete_intervals']
    need(len(spans)==len(rank['ranks'])==rank['matched']==60 and rank['probability_per_row']==1/60,'mass')
    need(len({t[0] for t in spans})==60 and all(d<a<b<day for d,a,b in spans),'rank dates')
    need(all(len(r)==16 and all(0<=v<=1 for v in r) for r in rank['ranks']),'rank matrix')
    params=fc['forecasts'][method]
    need(len(params)==16 and all(-1<=lo<=mid<=hi for lo,mid,hi in params),'quantiles')
    return state,daily,rank,fc,params


def floor_at_string(weight,nav,price):
    with localcontext() as ctx:
        ctx.prec=40
        return int(D(nav)*D(weight)/D(price))


def source(spec):
    model,day,name,method,symbol,focus=spec
    book=read(MOP+'nominal_backtest/result.json')['branches'][name]
    fc=read(MOP+'nominal_forecast_tape/result.json')
    ranks=read(MOP+'monthly_rank_tape/result.json')
    need(fc['input_sha256']['result.json']==sha((ROOT/MOP/'monthly_rank_tape/result.json').read_bytes()),'rank pin')
    state,daily,rank,pred,params=select(book,fc,ranks,model,day,method)
    ids=rank['ids']
    need(ids[rank['tickers'].index(symbol)]==focus,'ticker')
    positions={k:Q(v) for k,v in state['positions'].items()}
    universe=ids+sorted(positions.keys()-set(ids))
    need(set(universe)==state['targets'].keys() and all(v>0 and v.denominator==1 for v in positions.values()),'names')
    nav=Q(state['nav_usd'])
    need(nav>0 and all(Q(state[k])==Q(daily[k])>=0 for k in ('settled_cash_usd','dividend_receivables_usd',
         'unsettled_sales_usd','nav_usd')),'state')
    def sliced(f):
        return [r for r in rows(N2+f) if (r['model'],r['signal'])==(model,day)]
    decision,=sliced('decisions.csv')
    need(Q(decision['nav_usd'])==nav and Q(decision['cash_usd'])==Q(state['settled_cash_usd']),'decision')
    table=sliced('intervals.csv')
    need(len(table)==2*len(universe) and {r['security_id'] for r in table}==set(universe),'N2 support')
    package,=[batch for d,_,batch in book['submitted'] if d==day]
    need(package==state['full_local_orders'],'local orders')
    signed={k:Q(n) for k,n,_ in package}
    need(len(signed)==len(package),'duplicate submitted')
    values={}
    for k in universe:
        two=[r for r in table if r['security_id']==k]
        need(len(two)==2 and {r['direction'] for r in two}=={'up','down'},'N2 directions')
        n=positions.get(k,0)
        price=Q(two[0]['mark_price_usd'])
        target=state['targets'][k]
        quantity=nav*Q(target)/price
        for r in two:
            need(Q(r['mark_price_usd'])==price>0 and Q(r['held'])==n,'N2 price')
            need(r['mark_source']==('held_close' if n else 'signal_reference'),'mark kind')
            need(Q(r['saved_weight'])==Q(target) and Q(r['raw_target_shares_exact'])==quantity,'N2 target')
            need(int(r['raw_target_lots'])==int(quantity) and Q(r['raw_signed_before'])==int(quantity)-n,'raw')
            need(Q(r['submitted_signed_before'])==signed.get(k,0),'submitted')
        values[k]=dict(held=int(n),price=str(price),mark_source=two[0]['mark_source'],
                      archived_weight=target,raw_delta=int(quantity)-int(n),submitted=int(signed.get(k,0)))
    equity=sum(Q(v['price'])*v['held'] for v in values.values())
    need(equity==Q(daily['marked_positions_usd'])==Q(decision['marked_equity_usd']),'marks total')
    need(equity+sum(Q(state[k+'_usd']) for k in ('settled_cash','dividend_receivables','unsettled_sales'))==nav,'NAV')
    lot,=[r for r in rows(N2+'hq_lots.csv') if (r['series'],r['signal'],r['security_id'])==(name,day,focus)]
    n=values[focus]['held']
    price=Q(values[focus]['price'])
    need(n==int(lot['held']) and Q(lot['price_usd'])==price and Q(lot['signed_order'])==signed.get(focus,0),'HQ lot')
    need(nav*Q(state['targets'][focus])/price-n==Q(lot['target_shares_minus_held']),'threshold')
    c=price*n/nav
    machine=float(c)
    raw=Q(machine)
    price_str=next(row['mark_price_usd'] for row in table if row['security_id']==focus)
    lot_test=dict(exact_money=str(c),binary_ratio=str(raw),binary_text=repr(machine),
        exact_delta=int(nav*c/price)-n,binary_ratio_delta=int(nav*raw/price)-n,
        binary_text_delta=floor_at_string(str(machine),state['nav_usd'],price_str)-n,
        archived_raw_delta=int(nav*Q(state['targets'][focus])/price)-n,
        archived_submitted_delta=int(signed.get(focus,0)),n2_distance_shares=lot['target_shares_minus_held'])
    record=dict(model=model,day=day,branch=name,forecast=method,ids=ids,tickers=rank['tickers'],
        outside=universe[16:],focus=focus,symbol=symbol,nav_usd=state['nav_usd'],positions=values,
        training_dates=pred['training_dates'],last_train_exit=pred['last_train_exit'],
        last_rank_exit=max(z[-1] for z in rank['complete_intervals']),lot_test=lot_test,
        available_usd=state['settled_cash_usd'],claims_usd=state['dividend_receivables_usd'],
        unsettled_usd=state['unsettled_sales_usd'])
    inputs=([Q(values[k]['held'])*Q(values[k]['price'])/nav for k in universe],
            [Q(state['targets'][k]) for k in universe])
    return record,rank['ranks'],params,inputs


def interpolate(u,values,mode):
    a,b,c=values
    knots=[0.,.05,.5,.95,1.]
    y=[max(-1.,a-(b-a)/6),a,b,c,c+(c-b)/6]
    if u in knots:
        return y[knots.index(u)]
    i=next(i for i in range(4) if knots[i]<u<knots[i+1])
    slope=(y[i+1]-y[i])/(knots[i+1]-knots[i])
    dx=u-knots[i]
    product=Q(slope)*Q(dx)
    return float((Q(float(product)) if mode=='separate' else product)+Q(y[i]))


def matrix(ids,ranks,params,mode):
    R=[[interpolate(u,q,mode) for u,q in zip(row,params,strict=True)] for row in ranks]
    need(min(map(min,R))>=-1,'simple returns')
    blob=struct.pack('<960d',*(x for row in R for x in row))
    csvdata=(','.join(ids)+'\n'+''.join(','.join(map(repr,r))+'\n' for r in R)).encode()
    return [[Q(v) for v in row] for row in R],sha(blob),csvdata
