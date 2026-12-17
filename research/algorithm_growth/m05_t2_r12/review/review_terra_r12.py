import csv,json,hashlib,gzip,sys
from fractions import Fraction as Q
from pathlib import Path
from collections import defaultdict, Counter

C,S,T1,D=(Path(x) for x in sys.argv[1:5])
app=Path(sys.argv[5]) if len(sys.argv)>5 else None

def rows(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))

def load(path,pin=None):
    raw=path.read_bytes()
    if pin: assert hashlib.sha256(raw).hexdigest()==pin,path
    return json.loads(raw)

b=rows(C/'hq-pinned/research/hq_reviews/r11b/b_keys.csv')
q={x['key']:i for i,x in enumerate(rows(C/'hq-pinned/research/hq_reviews/r11/t2_queue.csv'),1)}
inputs=load(C/'run/inputs.json')
rev=inputs['adapter_commit']

assert rev=='ea2dfac08978552fa13d110268f1ad88142497f9'
pins={
    C/'hq-pinned/research/hq_reviews/r11b/b_keys.csv':'7ea007549ab9ea177151456348be4e5e3032a91bc58e9f846c56b5cbc426669c',
    C/'hq-pinned/research/hq_reviews/r11/t2_queue.csv':'8c65aa808663171e0185d4a519df7e498a2e0a2daad75961c27bba0b7c93eec2',
    C/'run/inputs.json':'501b1b85b80d84511020d125672d155c4d0759e08f0bab9c7f1c60273247665c',
    D/'inputs.json':'838b6e933d17d437410f22dafb4a2cffcea3968f80d979c6d6f8b6c0f847908a',
    D/'ordinary_events.csv':'5f4644f8f095466e85f60ec2e198822d66b93980047fd57e2050f07eb32830ce',
    D/'primary_conditions.csv':'d5a59efc3ac2a18d13d7c677927e971262b2226fc09c725419024b4228c21dd4',
    D/'nvt_conditions.csv':'a855e9740850f4374cca816ddddadcd4da0212ef4bb095907d286430b517c6bc',
    D/'dependent_rights.csv':'610142b4651f3c83a02c2011d7bc8699a948b354cd94c2f00bd716c9843ff918',
    D/'sale_release_boundary.csv':'1f43c0734f09a71072b93f0ed74a3d9ac5a50b684e2df0f1c00823d7d6208c21',
    D/'audit_summary.json':'71bad794437160c758076ba78c42cbf35fd3f6c69a3d1bd909b075b238182091',
}
for path,pin in pins.items():
    assert hashlib.sha256(path.read_bytes()).hexdigest()==pin,path

prior=load(S/'research/algorithm_growth/m05_t1_r10/evidence/results.json','9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58')
t1={x['book']:x for x in prior['results']}
regs={(r['ex_date'],r['security_id']):r for r in rows(D/'ordinary_events.csv')}
nv=("2019-04-17","CUSIP.G6700G107")
assert len(b)==30 and len(regs)==36
all_days=Counter()
expected_rows={}
all_claims={}
expected_bridge={}
examples=defaultdict(list)
coverage=Counter()
cash_totals,paid_sum,pay_days=Counter(),Counter(),Counter()

def gather(wire,trace):
    pos=defaultdict(Q)
    sales=defaultdict(Q)
    uncredited={}
    accruals={}
    events,spins,fill=defaultdict(list),defaultdict(list),defaultdict(list)
    for r in wire['events']: events[r['day']].append(r)
    for r in wire['spin_offs']: spins[r['day']].append(r)
    for d,i,n,p,f in trace['fills_common']: fill[d].append((i,Q(n),Q(p),Q(f)))
    fracs={(x['day'],x['parent']):x['child'] for x in wire['split_fractions']}
    pre,pretrade,bridge={}, {}, {}
    spend=Q(100000)
    assert len(wire['dates'])==253 and wire['dates']==[r['date'] for r in trace['daily_common']]
    for day,recon in zip(wire['dates'],trace['daily_common'],strict=True):
        spend+=sales.pop(day,Q())
        pre[day]=dict(pos)
        for event in sorted(events[day],key=lambda r:r['id']):
            aid=event['id']
            if not pos[aid]: continue
            assert not (event['basis_failure'] or event['cash_failure'])
            split=Q(event['split_ratio'])
            unit_price=Q(event['cash_usd'] or 0)
            assert split>0 and (split==1 or not unit_price)
            pos[aid]*=split
            if (day,aid) in fracs:
                pos[aid],r=divmod(pos[aid],1)
                pos[fracs[day,aid]]+=r
            if unit_price:
                key=day,aid
                payable=event['payable_on']
                assert payable>=day and key not in accruals
                accruals[key]=[pos[aid],unit_price,payable,None]
                uncredited[key]=accruals[key]
        for spin in sorted(spins[day],key=lambda r:r['parent']):
            pos[spin['child']]+=pos[spin['parent']]*Q(spin['numerator'],spin['denominator'])
        pretrade[day]=dict(pos)
        for aid,n,p,f in fill[day]:
            value=n*p
            assert abs(value)*Q(3,10000)==f
            if n>0:
                assert value+f<=spend
                spend-=value+f
            else:
                release=wire['releases'][day]
                assert release>day
                sales[release]-=value+f
            pos[aid]+=n
            assert pos[aid]>=0
        for key,(n,r,pay,_) in list(uncredited.items()):
            if pay<=day:
                uncredited.pop(key)
                accruals[key][3]=day
                spend+=n*r
        u=sum(sales.values(),Q())
        R=sum((n*r for n,r,_,_ in uncredited.values()),Q())
        pos=defaultdict(Q,{k:n for k,n in pos.items() if n})
        E=Q(recon['marked_positions_usd'])
        if 'daily_marks' in wire:
            E=sum((n*Q(wire['daily_marks'][day][k]) for k,n in pos.items()),Q())
        assert (spend,u,R,E,spend+u+R+E,len(pos),len(uncredited))==tuple(Q(recon[f]) for f in ('settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd','marked_positions_usd','nav_usd','position_count','receivable_count')),(day, recon)
        if day in ('2019-04-01','2019-04-02'):
            bridge[day]=(spend,u,R,dict(pos),{k:tuple(x) for k,x in uncredited.items()},dict(sales))
    return pre,pretrade,accruals,bridge

def delta_fn(old,alt,dates,schedule):
    end=dates[-1]
    exo,amt_o,credit_o=old
    exa,amt_a,credit_a=alt
    def cash(t, nxt=False):
        a,b=((credit and (credit<t if nxt else credit<=t)) and value or 0 for credit,value in ((credit_a,amt_a),(credit_o,amt_o)))
        return a-b
    def nav(t):
        return (amt_a if exa<=t else 0)-(amt_o if exo<=t else 0)
    pairs=[]
    for fo,ex in schedule.items():
        fields=tuple(x for x,b in (('NAV',nav(fo)),('C',cash(fo))) if b)
        if fields: pairs.append((fo,'signal_close',','.join(fields)))
        if cash(ex,True): pairs.append((ex,'execution_open','C'))
    pair=min(pairs,key=lambda x:(x[0],x[1]!='execution_open')) if pairs else ('','','')
    nr,nc=nav(end),cash(end)
    return (nr,nc,nr-nc,-nc),pair

term="2019-05-01"
sched_archive={r['mode']:r['scheduled_exec'] for r in json.loads(gzip.decompress((S/'research/algorithm_growth/annual_joint_caps/transfer/paths.json.gz').read_bytes()))['2018-04-30']}
for row in b:
    key,pin=row['key'],row['trace_sha256']
    _,mode,method,mask=key.split('/')
    schedule=sched_archive[int(mode)]
    if row['source']=='T1':
        tag=f'{method}-{mask}'
        wire=load(T1/f'{tag}.witness.json',t1[tag]['witness_sha256'])
        trace=load(T1/f'{tag}.trace.json',pin)
    else:
        d=C/'run'/f"{q[key]:02d}-{key.replace('/','-')}"
        attempts=list(p for p in d.glob('attempt-*') if (p/'result.json').is_file())
        if not attempts:
            coverage['pending']+=1
            continue
        p=max(attempts)
        r=load(p/'result.json')
        if r['status'] not in {'PASS','FAIL'}:
            coverage['other']+=1
            continue
        assert r['adapter_commit']==rev
        assert r['expected_trace_sha256']==pin==r['trace_sha256'] and r['key']==key
        cfg={'calendar_origin':'2018-04-30','mode':int(mode),'profile':'conservative','method':method,'ceiling_percent':20,'mask':mask}
        assert r['selected']==cfg and r['ordinal']==q[key]
        wire=load(p/'witness.json',r['witness_sha256'])
        trace=load(p/'trace.json',pin)
        assert wire['adapter_commit']==rev and wire['key']==key and wire['trace_sha256']==pin and wire['selected']==cfg
    assert wire['trace_sha256']==pin and set(trace['decisions'])==set(schedule)
    pre,pretrade,acc,bridge=gather(wire,trace)
    dates=wire['dates']
    coverage[row['source']]+=1
    expected_bridge[key]=bridge
    assert not pre["2018-05-01"].get("CUSIP.G7S00T104")
    all_days.update({'daily':len(dates),'settlement':sum(1 for _ in wire['releases']),'all_claims':len(acc)})
    cash_totals['terminal_R']+=Q(trace['daily_common'][-1]['dividend_receivables_usd'])
    for (dx,aid),(count,rate,due,credit) in acc.items():
        avail=next((x for x in dates if credit and x>credit), 'AFTER_TERMINAL' if credit else None)
        all_claims[key,dx,aid]=(count,rate,due,credit,avail)
        if credit:
            paid_sum['claims']+=1
            paid_sum['paid_usd']+=count*rate
            pay_days[credit]+=1
    locked={(x['day'],x['child']) for x in wire['locked_dividends']}
    if locked & (regs.keys() | {nv}): examples['locked_event_collision'].append(key)
    events={**regs,nv:{'amount_usd_per_nominal_share':'0.175','scheduled_pay_date':'2019-05-03','ticker':'NVT'}}
    for (d,a),event in events.items():
        p1,p2=(x[d].get(a,Q()) for x in (pre,pretrade))
        claim=acc.get((d,a))
        if not (p1 or p2 or claim):
            label='NO_ENTITLEMENT'
            deltas,where=(Q(),)*4,('','','')
        else:
            c,r,dd,credit=claim if claim else (p1,Q(),None,None)
            rate=Q(event['amount_usd_per_nominal_share'])
            payable=event['scheduled_pay_date']
            tgt_credit=next((x for x in dates if x>=max(d,payable)),None)
            if not c or (not claim and (p1!=p2 or any(xa==a and it[2]==payable for (_,xa),it in acc.items()))):
                label='UNKNOWN'
                deltas,where=None,None
            else:
                label='MATCH_MODEL' if claim and (r,dd,credit)==(rate,payable,tgt_credit) else 'MODEL_DIFFERENCE'
                deltas,where=delta_fn((d,c*r,credit),(d,c*rate,tgt_credit),dates,schedule)
                examples['positive'].append((key,event['ticker'],d,str(c),str(r),str(rate),dd,payable,credit,tgt_credit,[str(x) for x in deltas],where))
        expected_rows[key,d,a]=p1,p2,label,deltas,where

if app:
    summary=load(app/'appendix_summary.json')
    for f,pin in summary['private_sha256'].items(): assert hashlib.sha256((app/f).read_bytes()).hexdigest()==pin,f
    r1,r2=rows(app/'event-checks.csv'),rows(app/'nvt-checks.csv')
    actual={(r['key'],r['ex_date'],r['security_id']):r for r in r1+r2}
    assert len(r1)==1080 and len(r2)==30 and len(actual)==1110
    assert set(actual)=={(r['key'],day,aid) for r in b for day,aid in regs.keys()|{nv}}
    for k,row in actual.items():
        if row['status']=='UNKNOWN' and not row['units_open_pre_actions']: continue
        op,pre,status,ds,wh=expected_rows[k]
        assert Q(row['units_open_pre_actions'])==op and Q(row['units_pre_fills'])==pre,k
        assert row['status']==status,k
        if status!='UNKNOWN':
            assert tuple(Q(row[f]) for f in ('delta_nav_usd','delta_available_cash_usd','delta_R_usd','delta_stress_loss_usd'))==ds,k
            assert tuple(row[f] for f in ('first_earlier_input_change','first_input_type','first_changed_input_fields'))==wh,k
    claim_rows=rows(app/'full-claims.csv')
    linked=set(load(app/'bridge-private.json'))
    assert len(claim_rows)==len({(r['key'],r['ex_date'],r['security_id']) for r in claim_rows})
    assert {(r['key'],r['ex_date'],r['security_id']) for r in claim_rows}=={k for k in all_claims if k[0] in linked}
    if not coverage['pending'] and not coverage['other'] and summary['linked_t2_books']==27:
        assert len(linked)==30 and set(expected_rows)==set(actual)
        assert Counter(r['status'] for r in r1)==summary['registry_checks']
        assert Counter(r['status'] for r in r2)==summary['nvt_checks']
    for row in claim_rows:
        k=row['key'],row['ex_date'],row['security_id']
        n,r,d,credit,avail=all_claims[k]
        assert (n,r,n*r,d,credit or '',avail or '')==(Q(row['units_at_entitlement']),Q(row['rate_usd_per_share']),Q(row['accrued_usd']),row['payable_on'],row['modeled_credit'],row['first_available_open']),k
    for key,days in (load(app/'bridge-private.json')).items():
        for day,row in days.items():
            C0,U0,R0,hold,uclaims,sales=expected_bridge[key][day]
            assert (C0,U0,R0)==tuple(Q(row[f]) for f in ('settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd')),(key,day)
            assert {k:Q(x) for k,x in row['positions'].items()}==hold
            assert {k:Q(x) for k,x in row['unsettled_sales'].items()}==sales
            assert set((f['ex_date'],f['security_id']) for f in row['open_claims'])==set(uclaims)
    print("appendix_checked",sum(r['status']!='UNKNOWN' for r in r1),sum(r['status']!='UNKNOWN' for r in r2),[len(r1),len(r2)])
print("coverage",dict(coverage))
print("checks",all_days,"terminal_R",cash_totals['terminal_R'],"paid",paid_sum['claims'],"paid_usd",paid_sum['paid_usd'])
print("positive checks",len(examples['positive']),"locked collisions",examples['locked_event_collision'])
print("statuses",dict(Counter(r[2] for r in expected_rows.values())))

import copy
attempt=C/'run/01-2018-04-30-0-kelly-base/attempt-001'
w=load(attempt/'witness.json')
trace_original=load(attempt/'trace.json')
dates=w['dates']
x0,ex,*future=dates

def exactstr(number):
    from decimal import Decimal
    q=Q(number)
    return str(Decimal(q.numerator)/Decimal(q.denominator))
def dl(day,C,U,R,E,qty,claims):
    amounts=[day,C,U,R,E,C+U+R+E,qty,claims]
    keys=['date','settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd','marked_positions_usd','nav_usd','position_count','receivable_count']
    return dict(zip(keys,[day]+[exactstr(x) for x in amounts[1:]],strict=True))
def b_event():
    return dict(day=ex,id='A',basis_failure=False,cash_failure=False,split_ratio='1',cash_usd='1',payable_on=ex)
common={'dates':dates,'events':[b_event()],'spin_offs':[],'split_fractions':[],'releases':{ex:future[0]},'daily_marks':{d:{'A':'10'} for d in dates}}
c0=Q(100000)-Q('100.03')
c1=c0-Q('20.006')+10
unit_trace={'fills_common':[[x0,'A','10','10','0.03'],[ex,'A','2','10','0.006']],
'daily_common':[dl(x0,c0,0,0,100,1,0)]+[dl(d,c1,0,0,120,1,0) for d in dates[1:]]}
expected=gather(common,unit_trace)[2][ex,'A']
assert expected==[10,1,ex,ex]
sign_flip=copy.deepcopy(unit_trace)
sign_flip['fills_common'][-1][2]='-2'
# При продаже того же пакета на той же цене итоговый NAV остается прежним
sell_nav=c0+10+Q('19.994')+80
assert sell_nav==Q(sign_flip['daily_common'][1]['nav_usd'])
def rejects(name,w,trace):
    try:
        gather(w,trace)
    except AssertionError:
        print(name,'rejected')
    else:
        raise AssertionError(name)
rejects('ex-sign at same NAV and accrued right',common,sign_flip)
unaffordable=copy.deepcopy(common)
unaffordable['events'][0]['cash_usd']='20'
unaffordable['daily_marks']={d:{'A':'99960','B':'20'} for d in dates}
c_initial=Q(100000)-Q('99989.988')
assert c_initial<Q('20.006')<=c_initial+20
funded_late={'fills_common':[[x0,'A','1','99960','29.988'],[ex,'B','1','20','0.006']],
'daily_common':[dl(x0,c_initial,0,0,99960,1,0)]+[dl(d,c_initial+20-Q('20.006'),0,0,99980,2,0) for d in dates[1:]]}
rejects('payment after fills used before buying',unaffordable,funded_late)
bad=copy.deepcopy(trace_original)
before=next(r for r in bad['daily_common'] if Q(r['dividend_receivables_usd'])>=Q('.01'))
oldnav=before['nav_usd']
before['dividend_receivables_usd']=exactstr(Q(before['dividend_receivables_usd'])-Q('.01'))
before['settled_cash_usd']=exactstr(Q(before['settled_cash_usd'])+Q('.01'))
assert oldnav==before['nav_usd']
rejects('cent from rights to cash at same NAV on actual P1',w,bad)
