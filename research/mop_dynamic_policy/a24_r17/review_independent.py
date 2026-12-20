"""Независимая сверка A24 по формулам и сохраненным свидетелям."""

from collections import Counter, defaultdict
from datetime import date
from itertools import combinations, product
from pathlib import Path
import csv
import hashlib
import runpy

OUT = Path('research/mop_dynamic_policy/a24_r17')
IN = Path('research/hq_reviews/r17')
PINS = {'volume_2019_2020.csv':'5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0',
        'volume_2021.csv':'05bacfa8f15e132a33797bd64ce7a41f655424e85224d72fb860d5df441aa0f6'}
METRICS = ('D_1','D_10','G_1_to_10')
DIM = ('year','series_x','series_y','support','b','regime','side','metric')


def rows(p):
    with p.open(newline='') as f:
        yield from csv.DictReader(f)


def incoming(name):
    p=IN/name
    assert hashlib.sha256(p.read_bytes()).hexdigest()==PINS[name]
    return list(rows(p))


def key(r):
    return r['year'],r['security_id'],r['lag']


def dims(r):
    return tuple(r[x] for x in DIM)


def reduction(q,v,b,mode):
    missed=abs(q)-min(abs(q),b*v//10000)
    return missed if mode=='volume' else int(missed>0)


def order(q,side):
    return q if side=='both' or side=='buy' and q>0 or side=='sell' and q<0 else 0


def first_witness(a,c,b,mode,model,hi,fixed=None):
    if fixed is not None:
        return fixed,fixed
    a,c=abs(a),abs(c)
    step=10000//b
    if model=='independent':
        return (0,c*step) if hi else (a*step,0)
    if a==c:
        t=0
    elif mode=='volume':
        t=max(a,c) if (a<c)==hi else 0
    elif (a<c)!=hi:
        t=min(a,c)
    else:
        t=max(a,c) if min(a,c)==0 else 0
    return t*step,t*step


def sign(lo,hi):
    if lo>0: return 'positive'
    if hi<0: return 'negative'
    if lo==hi: return 'zero'
    if lo==0: return 'nonnegative_including_zero'
    if hi==0: return 'nonpositive_including_zero'
    return 'crosses_zero'


def calendar_test(original):
    check=runpy.run_path(str(OUT/'calc_2019_2020.py'))['validate_calendar']
    check(original)
    base=[dict(year=str(y),lag=date(y,m,1).isoformat(),signal=date(y,m,10).isoformat(),
               execution=date(y,m,20).isoformat()) for y,m in product((2019,2020),range(1,13))]
    check(base)
    changed=[[dict(base[0],**d),*base[1:]] for d in (
        {'lag':'2019-01-10'},{'lag':'2019-01-11'},{'execution':'2019-01-10'},
        {'execution':'2019-01-09'},{'execution':'2020-01-20'},{'lag':'2019-02-29'})]
    changed += [base + [dict(base[0],**d)] for d in (
        {'lag':'2019-01-03'},{'execution':'2019-01-23'},{'signal':'2019-01-11'},
        {'year':'2021','lag':'2021-01-01','signal':'2021-01-10','execution':'2021-01-20'})]
    changed += [base[1:],base[12:]]
    for sample in changed:
        try: check(sample)
        except (ValueError,AssertionError): continue
        raise AssertionError('mutated calendar accepted')
    print('calendar=PASS mutations=12 nonconsecutive_control=PASS')


def pair_test():
    for a,c,side,b,metric,model in product(range(-4,5),range(-4,5),(
            'buy','sell','both'),(1,10),('volume','count'),('shared','independent')):
        x,y=order(a,side),order(c,side)
        step=10000//b
        for fixed in (None,0,2*step+2):
            V=[fixed] if fixed is not None else [step*t for t in range(6)]
            samples=[(reduction(x,v,b,metric)-reduction(y,w,b,metric),v,w)
                     for v in V for w in ([v] if model=='shared' else V)]
            for hi in (False,True):
                e=(max if hi else min)(s[0] for s in samples)
                assert first_witness(x,y,b,metric,model,hi,fixed)==min(s[1:] for s in samples if s[0]==e)
    print('small_pair_enum=PASS')


def audit_books():
    source=incoming('volume_2019_2020.csv')
    calendar_test(source)
    T,days={},defaultdict(set)
    assert Counter(r['year'] for r in source)=={'2019':584,'2020':597}
    for r in source:
        lag,signal,execution=map(date.fromisoformat,(r['lag'],r['signal'],r['execution']))
        assert lag<signal<execution and execution.year==int(r['year'])
        days[r['year'],signal].add((lag,execution))
        v=r['lag_volume']
        assert bool(v)==(r['lag_status']=='Q_conditional') and (not v or int(v)>=0)
        metadata=tuple(r[x] for x in ('signal','execution','lag_status','lag_volume'))
        prev,orders=T.setdefault(key(r),(metadata,{}))
        s,q=r['series'],int(r['signed_order'])
        assert prev==metadata and s in 'ABCD' and s not in orders and q
        orders[s]=q
    assert all(len(d)==1 for d in days.values())
    assert Counter(y for y,_ in days)=={'2019':12,'2020':12}
    assert Counter(k[0] for k in T)=={'2019':218,'2020':214}
    assert Counter(k[0] for k,(m,_) in T.items() if m[3])=={'2019':25,'2020':49}
    checked=set()
    for r in rows(OUT/'output_keys.csv'):
        k=key(r)
        assert k not in checked
        checked.add(k)
        m,o=T[k]
        assert m==tuple(r[x] for x in ('signal','execution','status','conditional_volume'))
        assert all(r[s]==str(o.get(s,'')) for s in 'ABCD')
    assert checked==set(T)
    support={}
    for year in ('2019','2020'):
        for x,y in [(s,'') for s in 'ABCD']+list(combinations('ABCD',2)):
            support[year,x,y,'full']={k for k,(_,o) in T.items() if k[0]==year and (x in o or y in o)}
            if y:
                support[year,x,y,'common']={k for k,(_,o) in T.items() if k[0]==year and x in o and y in o}
    expected={p+q for p in support for q in product(('1','10'),('conditional_Q','all_free'),
                  ('buy','sell','both'),('volume','count'))}
    bounds=list(rows(OUT/'output_2019_2020_bounds.csv'))
    assert len(bounds)==768 and {dims(r) for r in bounds}==expected
    counts,sums,seen=Counter(),Counter(),defaultdict(set)
    for r in rows(OUT/'witness_2019_2020.csv'):
        d,k=dims(r),key(r)
        year,x,y,support_name,b,regime,side,metric=d
        model,extreme=r['model'],r['extreme']
        assert d in expected and extreme in ('min','max')
        assert model in (('shared','independent') if y else ('shared',))
        ident=d+(model,extreme)
        assert k in support[d[:4]] and k not in seen[ident]
        seen[ident].add(k)
        meta,o=T[k]
        a,c=order(o.get(x,0),side),order(o.get(y,0),side)
        fixed=int(meta[3]) if regime=='conditional_Q' and meta[3] else None
        assert r['volume_source']==('conditional_Q' if fixed is not None else 'free')
        assert (a,c)==(int(r['order_x']),int(r['order_y']))
        b=int(b)
        hi=extreme=='max'
        v,w=first_witness(a,c,b,metric,model,hi,fixed)
        u,z=reduction(a,v,b,metric),reduction(c,w,b,metric)
        if fixed is None:
            ac,cc=(abs(a),abs(c)) if metric=='volume' else (int(a!=0),int(c!=0))
            delta=abs(a)-abs(c)
            if metric=='count':
                delta=(delta>0)-(delta<0)
            lo,top=(-cc,ac) if model=='independent' else (min(0,delta),max(0,delta))
            assert u-z==(top if hi else lo)
        assert (v,w,u,z,u-z)==tuple(int(r[s]) for s in (
            'volume_x','volume_y','contribution_x','contribution_y','difference'))
        sums[ident]+=u-z
        counts[model]+=1
    assert counts=={'shared':226752,'independent':170064}
    signs=Counter()
    for r in bounds:
        d=dims(r)
        assert len(support[d[:4]])==int(r['keys'])
        L={}
        for model in ('shared','independent'):
            indices=[d+(model if d[2] else 'shared',e) for e in ('min','max')]
            assert all(seen[i]==support[d[:4]] for i in indices)
            lo,hi=(sums[i] for i in indices)
            L[model]=hi-lo
            assert (lo,hi,sign(lo,hi),hi-lo)==(
                int(r[model+'_min']),int(r[model+'_max']),r[model+'_sign'],int(r[model+'_width']))
        assert L['independent']-L['shared']==int(r['width_reduction'])
        if d[2]:
            assert L['independent']>L['shared']
            signs[r['shared_sign']]+=1
    assert signs=={'crosses_zero':564,'negative':6,'positive':6}
    print('2019_2020=PASS orders=1181 keys=432 bounds=768 witnesses=396816 strict_signs=12')


def metrics(a,c,v):
    x,y=v//10000,v//1000
    return (a-c-min(a,x)+min(c,x),a-c-min(a,y)+min(c,y),min(c,y)-min(c,x))


def audit_2021():
    source=incoming('volume_2021.csv')
    def key21(x):
        return x['security_id'],x['lag']
    assert len(source)==len({key21(x) for x in source})==155
    assert Counter(x['scope'] for x in source)=={'check_Q':34,'unresolved_active':103,'already_zero':18}
    all_rows=list(rows(OUT/'output_2021_rows.csv'))
    validation=list(rows(OUT/'output_2021_validation.csv'))
    R={(key21(r),r['mode'],r['metric']):r for r in all_rows}
    C={(key21(r),r['metric']):r for r in validation}
    assert len(all_rows)==len(R)==930 and len(validation)==len(C)==465
    count,aggregate=Counter(),defaultdict(lambda:[0,0])
    for x in source:
        k=key21(x)
        before,after=map(int,(x['quantity_before_5pct'],x['quantity_after_5pct']))
        a,c=abs(before),abs(after)
        assert before and c<=a and before*after>=0
        assert bool(x['lag_volume'])==(x['scope']=='check_Q')
        fixed=int(x['lag_volume']) if x['lag_volume'] else None
        pivots=[v for v in range(1000,10000*a+1,1000) if v<=1000*a or v%10000==0]
        anchor=pivots if fixed is None else pivots+[fixed]
        probes=sorted({0,*[v+j for v in anchor for j in (-1,0,1) if v+j>=0]})
        assert metrics(a,c,10000*a)==metrics(a,c,10000*a+1)==(0,0,0)
        count.update({'pivots':len(pivots),'probes':len(probes),'fixed':fixed is not None,
                      'actual':sum(metrics(a,c,v)!=metrics(a,c,v-1) for v in pivots)})
        scan=list(zip(*(metrics(a,c,v) for v in probes)))
        for i,m in enumerate(METRICS):
            vals=scan[i]
            lo,hi=min(vals),max(vals)
            w=(lo,probes[vals.index(lo)],hi,probes[vals.index(hi)])
            row=C[k,m]
            assert row['result']=='PASS' and row['conditional_V_checked']==x['lag_volume']
            assert (len(pivots),len(probes),*w)==tuple(int(row[z]) for z in (
                'distinct_changes','checked_volumes','minimum','V_min_first','maximum','V_max_first'))
            for mode in ('conditional_Q','all_free'):
                row=R[k,mode,m]
                assert row['lag_volume']==x['lag_volume']
                ev=w
                if fixed is not None and mode=='conditional_Q':
                    t=metrics(a,c,fixed)[i]
                    ev=(t,fixed,t,fixed)
                assert ev==tuple(int(row[z]) for z in ('minimum','V_min','maximum','V_max'))
                for scope in (x['scope'],'ALL'):
                    dst=aggregate[mode,scope,m]
                    dst[0]+=ev[0]
                    dst[1]+=ev[2]
    summary=list(rows(OUT/'output_2021_summary.csv'))
    assert len(summary)==24
    assert aggregate=={(r['mode'],r['scope'],r['metric']):[int(r['minimum']),int(r['maximum'])]
                       for r in summary}
    assert dict(count)=={'pivots':22167,'probes':66758,'fixed':34,'actual':22157}
    for a in range(6):
        for c in range(a+1):
            values=list(zip(*(metrics(a,c,v) for v in range(10000*a+2))))
            assert tuple(min(v) for v in values)==(0,0,0)
            assert tuple(max(v) for v in values)==(a-c,a-c,c-c//10)
    assert metrics(116,7,999)==(109,109,0) and metrics(116,7,1000)==(109,109,1)
    g=[metrics(10,10,v)[2] for v in range(100001)]
    assert max(g)==9 and g.index(9)==9000
    print('2021=PASS orders=155 bounds=930 summaries=24 pivots=22167 probes=66758 active_changes=22157')


if __name__=='__main__':
    assert int(1!=0)-int(2!=0)==0 and reduction(1,10000,1,'count')-reduction(2,10000,1,'count')==-1
    pair_test()
    audit_books()
    audit_2021()
