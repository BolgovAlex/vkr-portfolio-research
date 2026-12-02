"""Recompute all haircut breakpoints directly from NAV and terminal equity, then clip rates in two dimensions."""
from fractions import Fraction as F
import gzip,json,sys
from itertools import product
from pathlib import Path
src=Path(sys.argv[1])/'research/algorithm_growth/annual_joint_caps'
def read(p):
    return json.load(gzip.open(p,'rt') if p.suffix=='.gz' else p.open())
out=read(src/'information_series/continuous_haircut/result.json')
dates=read(src/'transfer/paths.json.gz')
dates['2020-12-31']=read(src/'paths.json.gz')
m=[F(1,9),F(4,9),F(4,9)]
def clip(poly,above):
    res=[]
    for a,b in zip(poly,poly[1:]+poly[:1]):
        sa,sb=above(*a),above(*b)
        if sa>=0: res.append(a)
        if sa*sb<0:
            res.append(tuple(x+sa/(sa-sb)*(y-x) for x,y in zip(a,b)))
    return res
def vertices(q,d):
    poly=[(F(0),F(0)),(F(1),F(0)),(F(1),F(1)),(F(0),F(1))]
    for inside in [lambda x,y: 9*q-x-4*y,lambda x,y: 4-9*q+x+4*y,lambda x,y:d-x+y,lambda x,y:d+x-y]:
        poly=clip(poly,inside)
    return [(x,y,(9*q-x-4*y)/4) for x,y in set(poly)]
def raw(method,names):
    cases={}
    for origin,items in dates.items():
        for cap in range(0,81,20):
            rows=[]
            for row in sorted(items,key=lambda r:r['mode']):
                b=row['results'][f'conservative/{method}/{cap}']
                rows.append([(100000-F(b[x]['nav_usd']),F(b[x]['retained_equity_usd'])) for x in names])
                for name,(loss,eq) in zip(names,rows[-1]):
                    assert b[name]['complete'] and b[name]['marks']==253 and eq>=0
                    assert F(b[name]['loss_usd'])==loss
            cases[origin,cap]=rows
    return cases
counts=0; comparisons=0; checked=set()
delta=F(1,10**11)
for c in out['comparisons']:
    fam=c['family']; method=c['method']; q=F(c['q']); d=F(c['delta'])
    names=['base']+(['pair_12','pair_34'] if fam=='series' else ['pair_13','pair_24'])
    cases=raw(method,names)
    cut={F(0),F(1,5)}
    events=set()
    for (date,cap),rows in cases.items():
        for mode,bucket in enumerate(rows):
            for name,(loss,eq) in zip(names,bucket):
                if eq:
                    candidate=(10000-loss)/eq
                    if 0<=candidate<=F(1,5):
                        cut.add(candidate); events.add((candidate,date,cap,mode,name,loss,eq))
    from_file={(F(record['haircut']),book['calendar_origin'],book['cap_pct'],book['regime'],book['branch'],F(book['loss_without_haircut_usd']),F(book['retained_equity_usd'])) for record in out['risk_event_thresholds'][method+'/'+fam] for book in record['books']}
    assert events==from_file
    cuts=sorted(cut)
    hs=cut|{(a+b)/2 for a,b in zip(cuts,cuts[1:])}|{v for a in cut for v in (a-delta,a+delta) if 0<=v<=F(1,5)}
    laws=vertices(q,d)
    examples={}
    for h in hs:
        calendar_risks={}
        for (date,cap),rows in cases.items():
            indicators=[[int(loss+h*eq>10_000) for loss,eq in row] for row in rows]
            risk=max(sum(w*((1-r)*b+r*(u+v)/2) for w,r,(b,u,v) in zip(m,rates,indicators)) for rates in laws)
            calendar_risks[date,cap]=risk
            counts+=1
        passed=[cap for cap in range(0,81,20) if max(calendar_risks[date,cap] for date in dates)<=F(1,100)]
        actual=[p for p in c['phases'] if (F(p['from'])<h or p['from_inclusive'] and F(p['from'])==h) and h<=F(p['through'])]
        assert len(actual)==1 and actual[0]['admission']=={'passing_caps_pct':passed,'selected_pct':max(passed)}
        comparisons+=1
        if d==1 and method=='kelly':
            cap=60 if fam=='series' else 80
            crit=F(1583177449,8289430000) if fam=='series' else F(3030577,29381250)
            if h in [crit,crit+delta]: examples[h]=(max(passed),calendar_risks['2018-04-30',cap])
    if examples:
        print(fam,'q',q,'delta',d,'h_cap_and_crisis_calendar_risk',sorted(examples.items()))
    checked.add((fam,method,q,d))
print('slices',len(checked),'whole_passing_set_checks',comparisons,'individual_risks',counts)
