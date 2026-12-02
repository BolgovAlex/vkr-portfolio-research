"""Exact independent verifier. Pass the repository root as its sole argument."""
import gzip
import json
import random
import sys
from fractions import Fraction as F
from functools import lru_cache
from itertools import combinations
from pathlib import Path

root = Path(sys.argv[1]) / 'research/algorithm_growth/annual_joint_caps'

def read(name):
    file = root/name
    with (gzip.open(file,'rt') if file.suffix == '.gz' else file.open()) as source:
        return json.load(source)

new = read('information_series/within_sign/result.json')
old = read('information_series/result.json.gz')['risk_rows']
books = read('transfer/paths.json.gz')
books['2020-12-31'] = read('paths.json.gz')
m = [F(1,9), F(4,9), F(4,9)]

def clip(polygon, metric):
    result = []
    for a,b in zip(polygon, polygon[1:]+polygon[:1]):
        sa,sb = metric(*a),metric(*b)
        if sa >= 0:
            result.append(a)
        if sa*sb < 0:
            ratio = sa/(sa-sb)
            result.append(tuple(x+ratio*(y-x) for x,y in zip(a,b)))
    return result

@lru_cache(None)
def polygon(q, delta):
    square = [(F(0),F(0)), (F(1),F(0)), (F(1),F(1)), (F(0),F(1))]
    for inside in (lambda x,y: 9*q-x-4*y,lambda x,y: 4-9*q+x+4*y,
                   lambda x,y: delta+x-y,lambda x,y: delta-x+y):
        square = clip(square, inside)
    assert square
    return tuple((x,y,(9*q-x-4*y)/4) for x,y in set(square))

@lru_cache(None)
def worst(q,delta,base_coeff,diff_coeff):
    return base_coeff + max(sum(a*b for a,b in zip(diff_coeff,v)) for v in polygon(q,delta))

def envelope(planes,q,delta):
    return min(a+b*q+c*delta for a,b,c in planes)

def parse_map(entry,q,delta):
    points = {F(x): [(c,F(bound)) for c,bound in rows] for x,rows in entry['at_q']}
    if q in points: rows = points[q]
    else:
        matches = [r for l,h,r in entry['on_open_q_intervals'] if F(l)<q<F(h)]
        assert len(matches)==1
        rows = [(c,F(line['constant'])+F(line['q'])*q) for c,line in matches[0]]
    return next(c for c,r in rows if delta<=r)

def intersect(a,b,delta):
    (c,s,t),(C,S,T)=a,b
    if S==s: return None
    return (c-C+(t-T)*delta)/(S-s)

def lerp(points,q):
    for (a,y),(b,z) in zip(points,points[1:]):
        if a<=q<=b:
            return y+(z-y)*(q-a)/(b-a)
    raise ValueError(q)

raw={}
plane_store={}
curves=0
curve_points=0
min_margin = None
families = {'series':('pair_12','pair_34'),'separated':('pair_13','pair_24')}
for group, caps in new['risk_surfaces'].items():
    method,haircut,family=group.split('/',1)[0], group.split('haircut=')[1].rsplit('/',1)[0],group.rsplit('/',1)[1]
    h=F(haircut)
    raw[group]={}
    for cap, records in caps.items():
        cap = int(cap)
        raw[group][cap]={}
        assert {rec['origin'] for rec in records}==set(books) and len(records)==3
        for record in records:
            date=record['origin']
            rows=sorted(books[date],key=lambda item:item['mode'])
            assert [r['mode'] for r in rows]==[0,1,2]
            assert [F(r['market']['weight']) for r in rows]==m
            base, affected=[],[]
            for row in rows:
                leaves=row['results'][f'conservative/{method}/{cap}']
                crosses={}
                for name in ('base',*families[family]):
                    leaf=leaves[name]
                    assert leaf['complete'] and leaf['marks']==253
                    loss=100000-F(leaf['nav_usd'])+h*F(leaf['retained_equity_usd'])
                    distance=abs(loss-10000)
                    min_margin=distance if min_margin is None else min(distance,min_margin)
                    crosses[name]=int(loss>10000)
                base.append(crosses['base'])
                affected.append(F(sum(crosses[x] for x in families[family]),2))
            assert base==record['base_indicators']
            assert affected==list(map(F,record['pair_fractions']))
            raw[group][cap][date]=sum(a*b for a,b in zip(m,base)),tuple(a*(c-b) for a,b,c in zip(m,base,affected))
            planes=tuple(tuple(F(p[k]) for k in ('constant','q','delta')) for p in record['planes'])
            plane_store[group,cap,date]=planes
            for delta,info in [(0,'first_sign'),(1,'full_path')]:
                curve=[tuple(map(F,xy)) for xy in old[f'{date}/{method}/{cap}/{haircut}/{info}/{family}']['upper']]
                cuts={q for q,r in curve}
                for a,b in combinations(planes,2):
                    q=intersect(a,b,delta)
                    if q is not None and 0<q<1: cuts.add(q)
                ordered=sorted(cuts)
                cuts.update((a+b)/2 for a,b in zip(ordered,ordered[1:]))
                for q in cuts:
                    check=worst(q,delta,*raw[group][cap][date])
                    assert check == lerp(curve,q) == envelope(planes,q,delta)
                curves+=1
                curve_points+=len(cuts)

rng=random.Random(30144)
pairs={(F(rng.randrange(10001),10000),F(rng.randrange(10001),10000)) for _ in range(167)}
epsilon=F(1,10**8)
for q0 in map(F,['0','1/100','1/50','1/40','1/20','1/10','19/20','97/100','99/100','1']):
    for q in {q0,q0+epsilon,q0-epsilon}:
        if not 0<=q<=1: continue
        fronts={F(0),F(1),F(27,400),F(9,200),F(9,80),F(9,40)-9*q/4,-F(171,80)+9*q/4,F(9,80)-9*q/4,F(9,40)-9*q}
        for d0 in fronts:
            for d in {d0-epsilon,d0,d0+epsilon}:
                if 0<=d<=1: pairs.add((q,d))

checks=0
ceiling_checks=0
for group, capbooks in raw.items():
    for q,delta in pairs:
        feasible=[]
        for cap,sources in capbooks.items():
            risks=[]
            for date,coeff in sources.items():
                probability=worst(q,delta,*coeff)
                assert probability==envelope(plane_store[group,cap,date],q,delta)
                risks.append(probability)
                checks+=1
            if max(risks)<=F(1,100):feasible.append(cap)
        selected=max(feasible)
        assert selected==parse_map(new['common_maxima'][group],q,delta), (group,q,delta,feasible)
        if group.startswith('markowitz/'): assert selected==20
        ceiling_checks+=1
print('raw_calendar_method_cap_haircut_family_rows',sum(len(sources) for caps in raw.values() for sources in caps.values()))
print('minimum_distance_to_strict_loss_threshold_USD',float(min_margin))
print('curves_endpoint',curves,'curve_points',curve_points)
print('distinct_q_delta',len(pairs),'risk_checks',checks,'ceiling_checks',ceiling_checks)
for family,cap,qs,ds in [('series',80,'1/20','9/80'),('series',60,'97/100','9/200'),('separated',80,'1/50','27/400'),('separated',80,'2000001/100000000','27/400'),('separated',80,'2000001/100000000','4499991/100000000')]:
    key='kelly/haircut=1/5/'+family
    q,d=F(qs),F(ds)
    risks={date:worst(q,d,*coeff) for date,coeff in raw[key][cap].items()}
    print(family,'cap',cap,'q',q,'delta',d,'worst',max(risks.values()),'origin',max(risks,key=risks.get),'selected',parse_map(new['common_maxima'][key],q,d))
