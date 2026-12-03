"""Independent exact M05 check using the convex hull of all cell endpoint policies."""
from fractions import Fraction as F
from collections import Counter
from itertools import product, pairwise
from pathlib import Path
import gzip, hashlib, json, sys

base = Path(sys.argv[1]) / 'research/algorithm_growth/annual_joint_caps'
def read(p):
    p = base / p
    return json.loads(gzip.decompress(p.read_bytes()) if p.suffix == '.gz' else p.read_bytes())
def hx(data):
    return hashlib.sha256(data).hexdigest()

sub = 'information_series/family_composition/'
plan = read(sub+'protocol.json')
assert all(hx((base/n).read_bytes()) == h for n,h in plan['inputs_sha256'].items())
res = read(sub+'result.json')
assert res['protocol_sha256'] == hx((base/(sub+'protocol.json')).read_bytes())
prior = read('information_series/result.json.gz')['risk_rows']
books = {**read('transfer/paths.json.gz'),'2020-12-31':read('paths.json.gz')}
assert sorted(books) == ['2017-03-31', '2018-04-30','2020-12-31']
modes = {r['id']:r for r in read('calibration.json')['regimes']}
groups = {'independent':{},'first_sign':{},'full_path':{}}
w = {}
for k,r in modes.items():
    w[k] = F(r['weight'])
    x = r['levels']
    assert len(x)==253
    sign = 'positive' if x[1]>x[0] else 'negative' if x[1]<x[0] else 'zero'
    for name,key in [('independent','all'),('first_sign',sign),('full_path',hx(json.dumps(x,separators=(',',':')).encode()))]:
        groups[name].setdefault(key,[]).append(k)
assert sum(w.values()) == 1
assert sorted(map(len,groups.values())) == [1,2,3]
families = {'series':('pair_12','pair_34'),'separated':('pair_13','pair_24')}
alpha = F(1,100)

def hull(cells, choices):
    # For every tuple of cell endpoint policies project the point to (q, risk)
    best = {}
    for corners in product(choices,repeat=len(cells)):
        q = sum(m for (m,c),i in zip(cells,corners) if i!='base')
        risk = sum(c[i] for (m,c),i in zip(cells,corners))
        best[q]=max(best.get(q,-1),risk)
    upper = []
    for x,y in sorted(best.items()):
        while len(upper)>1:
            (a,b),(c,d)=upper[-2:]
            if (d-b)*(x-c)>(y-d)*(c-a):
                break
            upper.pop()
        upper.append((x,y))
    return upper

def interp(curve, x):
    for (a,b),(c,d) in pairwise(curve):
        if a<=x<=c: return b+(x-a)*(d-b)/(c-a)
    raise AssertionError((curve,x))
def rational_curve(c):
    return [(F(x),F(y)) for x,y in c]
def knots(curves):
    return {x for curve in curves for x,y in curve}
def mids(points):
    order=sorted(points)
    return { (l+r)/2 for l,r in pairwise(order) }
def probe(curves):
    p=knots(curves)
    return p|mids(p)
def upper_matches(target, references):
    curves=[target]+references
    p=knots(curves)
    # A crossing of reference segments can give a new knot to their upper envelope
    for a,b in pairwise(sorted(p)):
        for ci,cj in product(references,repeat=2):
            left=interp(ci,a)-interp(cj,a)
            right=interp(ci,b)-interp(cj,b)
            if left*right<0: p.add(a+(b-a)*left/(left-right))
    for q in p|mids(p):
        assert interp(target,q)==max(interp(c,q) for c in references)
def admits(curves):
    p=knots(curves)
    for curve in curves:
        for (x,a),(y,b) in pairwise(curve):
            if (a-alpha)*(b-alpha)<0: p.add(x+(y-x)*(alpha-a)/(b-a))
    ok=lambda q: all(interp(c,q)<=alpha for c in curves)
    parts=[(q,q) for q in p if ok(q)]+[(a,b) for a,b in pairwise(sorted(p)) if ok((a+b)/2)]
    out=[]
    for a,b in sorted(parts):
        if out and a<=out[-1][1]: out[-1]=(out[-1][0],max(out[-1][1],b))
        else: out.append((a,b))
    return {'fixed_q_closed_intervals':[[str(a),str(b)] for a,b in out], 'uncertain_q_through':str(out[0][1]) if out and out[0][0]==0 else None}

dominants=Counter()
observed=Counter()
cal_curves={}
equality_books=[]
point_count=0
pure_point_count=0
positive_receipt_q=Counter()
critical=[]
origins=sorted(books)
for origin,method,cap,haircut,info in product(origins,['kelly','markowitz'],[0,20,40,60,80],['0','1/5'],groups):
    key=f'{origin}/{method}/{cap}/{haircut}/{info}'
    row=res['risks_by_calendar'][key]
    cells=[]
    weights={}
    per_mode={}
    for record in books[origin]:
        k=record['mode']
        assert F(record['market']['weight'])==w[k]
        mb=record['results'][f'conservative/{method}/{cap}']
        assert set(mb)=={'base',*families['series'],*families['separated']}
        ev={}
        for mask,b in mb.items():
            assert b['complete'] and b['marks']==253
            loss=F(100000)-F(b['nav_usd'])+F(haircut)*F(b['retained_equity_usd'])
            assert loss==F(b['loss_usd'])+F(haircut)*F(b['retained_equity_usd'])
            ev[mask]=int(loss>10000)
            if loss==10000: equality_books.append((key,k,mask))
        per_mode[k]=ev
    for group,ks in groups[info].items():
        m=sum(w[k] for k in ks)
        v={'base':sum(w[k]*per_mode[k]['base'] for k in ks)}
        for family,masks in families.items():
            v[family]=sum(w[k]*per_mode[k][mask]/2 for k in ks for mask in masks)
        weights[group]=(m,v)
        cells.append((m,v))
    dom={f for f in families if all(v[f]==max(v[z] for z in families) for m,v in cells)}
    assert set(row['cellwise_dominant_families'])==dom
    dominants[(info,','.join(sorted(dom)))]+=1
    mix=hull(cells,['base',*families])
    fixed=[hull(cells,['base',f]) for f in families]
    upper_matches(rational_curve(row['mixed_family_risk']),[mix])
    upper_matches(rational_curve(row['pure_family_risk']),fixed)
    for f,c in zip(families,fixed):
        old=rational_curve(prior[key+'/'+f]['upper'])
        upper_matches(old,[c])
        pure_point_count+=len(knots([old,c]))
    assert F(row['max_gap'])==0 and dom
    mlist=[m for m,v in cells]
    all_q={sum(m for m,i in zip(mlist,flags) if i) for flags in product([0,1],repeat=len(cells))}
    point_count+=len(all_q | mids(all_q))
    assert interp(mix,0)==sum(w[k]*per_mode[k]['base'] for k in modes)
    assert interp(mix,1)==sum(max(v[f] for f in families) for m,v in cells)
    assert set(row['attaining_laws'])=={'maximum_gap','half'}
    for label,witness in row['attaining_laws'].items():
        q=F(witness['q']); assert q==({'maximum_gap':1,'half':F(1,2)}[label]); positive_receipt_q[str(q)]+=1
        actual_risk=F(0); refusal=Counter()
        for group,ks in groups[info].items():
            m,v=weights[group]
            x=F(witness['mass_by_cell'][group])
            assert 0<=x<=m
            p=x/m
            for k in ks:
                actual_risk+=w[k]*(1-p)*per_mode[k]['base']
                for mask in families[witness['family_by_cell'][group]]:
                    mass=w[k]*p/2
                    actual_risk+=mass*per_mode[k][mask]
                    for date in books[origin][next(i for i,r in enumerate(books[origin]) if r['mode']==k)]['masks'][mask]['dates']: refusal[date]+=mass
        assert len(refusal)==4 and set(refusal.values())=={q/2}
        assert [F(a) for a in witness['per_date_refusal_mass'].values()]==[q/2]*4
        assert sum(map(F,witness['mass_by_cell'].values()))==q
        assert actual_risk==interp(mix,q)==F(witness['exceedance'])
    cal_curves.setdefault((method,cap,haircut,info),[]).append((mix,fixed))
    if method=='kelly' and cap==80 and haircut=='1/5' and info in ('first_sign','full_path'):
        bound=F(1,40) if info=='first_sign' else F(1,100)
        critical.append((origin,info,[(str(q),str(interp(mix,q))) for q in (0,bound-F(1,1000000),bound,bound+F(1,1000000),1)]))
    observed[info]+=1
assert len(res['risks_by_calendar'])==180 and sorted(observed.values())==[60]*3
assert len(res['admission_across_calendars'])==len(cal_curves)==60
for key,curves in cal_curves.items():
    method,cap,h,info=key
    cell=res['admission_across_calendars'][f'{method}/{cap}/{h}/{info}']
    assert cell['mixed']==admits([m for m,fs in curves])
    assert cell['pure']==admits([f for m,fs in curves for f in fs])
    for q,y in cell['mixed_minus_pure_worst_calendar_risk']:
        assert F(y)==max(interp(m,F(q)) for m,_ in curves)-max(interp(f,F(q)) for _,fs in curves for f in fs)==0
for info,q in [('first_sign','1/40'),('full_path','1/100')]:
    bound=F(q)
    worst=lambda v:max(interp(m,v) for m,fs in cal_curves['kelly',80,'1/5',info])
    assert worst(bound-F(1,1000000))<alpha and worst(bound)==alpha and worst(bound+F(1,1000000))>alpha
    assert res['admission_across_calendars']['kelly/80/1/5/'+info]['mixed']['fixed_q_closed_intervals']==[['0',q]]
assert res['admission_across_calendars']['kelly/60/1/5/first_sign']['mixed']['fixed_q_closed_intervals']==[]

# Counterexample from book-level losses. Every base and the two masks of the wrong family equal the threshold.
counter_cells=[]
for high in families:
    m=F(1,2); v={'base':m*int(F(10000)>10000)}
    for family,masks in families.items():
        losses=[10001 if family==high else 10000 for mask in masks]
        v[family]=sum(m*int(x>10000)/2 for x in losses)
    counter_cells.append((m,v))
counter_mixed=hull(counter_cells,['base',*families])
counter_pure=[hull(counter_cells,['base',f]) for f in families]
for q in [F(0),F(1,4),F(1,2),F(3,4),F(1)]:
    assert interp(counter_mixed,q)==q and max(interp(f,q) for f in counter_pure)==min(q,F(1,2))
assert res['checks']['vertex_points']==point_count==1260
assert res['checks']['pure_curve_points']==pure_point_count==1080
assert res['checks']['witnesses']==sum(positive_receipt_q.values())==360

def bytes_hash(rel): return hx((base/(sub+rel)).read_bytes())
print(json.dumps({'result':'passed','file_hashes':{n:bytes_hash(n) for n in ['protocol.json','run.py','result.json']},'dominance':{str(k):v for k,v in dominants.items()},'old_knots':pure_point_count,'vertex_probes':point_count,'attainment_q':positive_receipt_q,'book_equal_10000':len(equality_books),'k80_boundary_checks':critical,'artificial_losses':[10000,10001],'counterexample_at_q_1':['1/2','1']}, indent=2))
