"""M4 input receipts, two fixed branches and one candidate face per state."""
import csv
from collections import Counter
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
M3=ROOT/'S09_M3'
LOCK='8469ff54c2e5e97e45cc94d6314f87718b73717392e918b84e2622ae51d36f46'
HQ='research/hq_reviews/r17/'
BOOKS={'H':('historical_standard','history'),'B':('boosted_standard','boosted_market')}
FIRST=[('H','2020-01-31'),('B','2020-04-30')]
FOCUS={FIRST[0]:'CUSIP.713448108',FIRST[1]:'CUSIP.92343V104'}


def need(ok,message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_bytes())


def verify():
    raw=(HERE/'inputs.json').read_bytes()
    need(sha(raw)==LOCK,'M4 input pins')
    pins=json.loads(raw)
    for key,h in pins['files'].items():
        need(sha((ROOT/key).read_bytes())==h,key)
    for key,h in read(HQ+'inputs.json').items():
        if key in pins['files']:
            need(pins['files'][key]==h,'HQ '+key)
    for key,h in read('S09_M3/outputs.json').items():
        need(pins['files']['S09_M3/'+key]==h,'M3 '+key)
    sys.path.insert(0,str(M3))
    import source
    need(Path(source.__file__).resolve()==M3/'source.py','source origin')
    need(source.verify()['base']==pins['base'],'BASE and N2')
    return pins


def keyed(data,key):
    result={key(r):r for r in data}
    need(len(result)==len(data),'duplicate key')
    return result


class Archive:
    def __init__(self):
        from source import MOP,N2,rows
        self.decisions=keyed([r for r in rows(N2+'decisions.csv') if r['model'] in BOOKS],
                              lambda r:(r['model'],r['signal']))
        self.order=FIRST+sorted(set(self.decisions)-set(FIRST),key=lambda p:(p[1],p[0]=='B'))
        need(len(self.order)==len(self.decisions)==24 and
             {d for m,d in self.order if m=='H'}=={d for m,d in self.order if m=='B'},'schedule')
        self.names={v[0]:k for k,v in BOOKS.items()}
        self.near=keyed([r for r in rows('research/hq_reviews/r15/lots.csv') if r['series'] in self.names],
                        lambda r:(self.names[r['series']],r['signal'],r['security_id']))
        need(Counter(k[0] for k in self.near)=={'H':38,'B':4},'queue')
        self.intervals=keyed([r for r in rows(N2+'intervals.csv') if r['model'] in BOOKS],
            lambda r:(r['model'],r['signal'],r['security_id'],r['direction']))
        self.hq=keyed([r for r in rows(HQ+'packets.csv') if r['model'] in BOOKS and r['rule']=='archive'],
            lambda r:(r['model'],r['signal'],r['security_id']))
        self.cash=keyed([r for r in rows(HQ+'limits.csv') if r['model'] in BOOKS and
            r['rule']=='archive' and r['scenario']=='start'],lambda r:(r['model'],r['signal']))
        need(len(self.intervals)==880 and len(self.hq)==440 and len(self.cash)==24,'scope')
        self.books=read(MOP+'nominal_backtest/result.json')['branches']
        self.fc=read(MOP+'nominal_forecast_tape/result.json')
        rank=MOP+'monthly_rank_tape/result.json'
        self.ranks=read(rank)
        need(self.fc['input_sha256']['result.json']==sha((ROOT/rank).read_bytes()),'rank link')
        self.prior=read('S09_M3/results.json')

    def get(self,model,day):
        from source import select
        name,method=BOOKS[model]
        book=self.books[name]
        s,daily,rank,fc,params=select(book,self.fc,self.ranks,model,day,method)
        ids=rank['ids']
        held={k:Q(x) for k,x in s['positions'].items()}
        universe=ids+sorted(held.keys()-set(ids))
        need(set(universe)==set(s['targets']) and all(v>0 and v.denominator==1 for v in held.values()),'support')
        dec=self.decisions[model,day]
        need(len(universe)==int(dec['targets']) and len(held)==int(dec['held']),'population')
        nav=Q(s['nav_usd'])
        need(nav==Q(dec['nav_usd'])>0,'NAV positive')
        for key,d in [('nav_usd','nav_usd'),('settled_cash_usd','cash_usd'),
                      ('unsettled_sales_usd','unsettled_usd'),('dividend_receivables_usd','receivables_usd')]:
            need(Q(daily[key])==Q(s[key])==Q(dec[d])>=0,day+' '+key)
        package,=[batch for t,_,batch in book['submitted'] if t==day]
        need(s['full_local_orders']==package,'local packet')
        sent={k:Q(v) for k,v,_ in package}
        need(len(package)==len(sent)==int(dec['baseline_submitted_rows']),'submitted rows')
        records={}
        for k in universe:
            n=int(held.get(k,0))
            arch=s['targets'][k]
            ref=self.hq[model,day,k]
            price=Q(ref['mark'])
            need(price>0 and Q(ref['held'])==n,'HQ state')
            raw=nav*Q(arch)/price
            order=int(raw)-n
            need(order==Q(ref['raw']) and Q(ref['sent'])==sent.get(k,0),'HQ submission')
            with localcontext() as ctx:
                ctx.prec=40
                need(int(D(s['nav_usd'])*D(arch)/D(ref['mark']))==int(raw),'decimal raw')
            for side in ('up','down'):
                row=self.intervals[model,day,k,side]
                need(Q(row['held'])==n and price==Q(row['mark_price_usd']) and
                     row['mark_source']==('held_close' if n else 'signal_reference'),'N2 mark')
                need(Q(row['saved_weight'])==Q(arch) and Q(row['raw_target_shares_exact'])==raw and
                     Q(row['raw_target_lots'])==int(raw),'N2 floor')
                need(Q(row['raw_signed_before'])==order and
                     Q(row['submitted_signed_before'])==sent.get(k,0),'N2 packet')
            if (model,day,k) in self.near:
                r=self.near[model,day,k]
                need(Q(r['held'])==n and price==Q(r['price_usd']) and Q(r['target_shares_minus_held'])==raw-n
                     and Q(r['signed_order'])==sent.get(k,0),'R15')
            records[k]=dict(held=n,price=str(price),mark_source=row['mark_source'],
                            archived_weight=arch,raw_delta=order,submitted=int(sent.get(k,0)))
        equity=sum(Q(v['price'])*v['held'] for v in records.values())
        need(equity==Q(dec['marked_equity_usd'])==Q(daily['marked_positions_usd']),'equity')
        need(nav==equity+sum(Q(s[k+'_usd']) for k in
             ('settled_cash','unsettled_sales','dividend_receivables')),'money identity')
        data=dict(model=model,day=day,branch=name,forecast=method,ids=ids,tickers=rank['tickers'],
            outside=universe[16:],nav_usd=s['nav_usd'],positions=records,training_dates=fc['training_dates'],
            last_train_exit=fc['last_train_exit'],last_rank_exit=max(z[-1] for z in rank['complete_intervals']),
            available_usd=s['settled_cash_usd'],claims_usd=s['dividend_receivables_usd'],
            unsettled_usd=s['unsettled_sales_usd'])
        if (model,day) in FIRST:
            old,=[r for r in self.prior['states'] if r['model']==model]
            need(all(v==old[k] for k,v in data.items()),'M3 state')
        money=[Q(records[k]['price'])*records[k]['held']/nav for k in universe]
        w=[Q(s['targets'][k]) for k in universe]
        return data,rank['ranks'],params,money,w,package
