"""Audit conditional tail bounds directly from terminal daily-ledger components, no project imports."""
import gzip
import json
import random
import sys
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

p = Path(sys.argv[1]) / 'research/stages/s09/conditional_path_2020'
new = json.loads((p/'forecast_tail_robustness/result.json').read_text())['comparisons']
r26 = json.loads((p/'annual_forecast_pair/sensitivity_summary.json').read_text())['sensitivity']['series']
r27 = json.loads((p/'hp_carry_sensitivity/checkpoints/summary.json').read_text())['post_hoc']
arms=('relative_fixed_blend','relative_ml_joint')
m_weights=(1,4,4)
weighted_units=3600
conditional_units=400
tails=(36,180)
rng=random.Random(30144)
labels={'series_R26':(r26,'series',None),'separated_price_only':(r27['price_only'],'separated','price_only'),'separated_price_and_dividend':(r27['price_and_dividend'],'separated','price_and_dividend')}
files=set()
def dollars(number): return str(round(float(number),6))

def tail(values, weights, k):
    # Upper tail evaluated independently through threshold exceedance and ES variational formula
    atoms=sorted({v for v,w in zip(values,weights) if w})
    VaR=min(t for t in atoms if sum(w for w,x in zip(weights,values) if x>t)<=k)
    ES=min(F(k*t+sum(w*max(x-t,0) for w,x in zip(weights,values)),k) for t in atoms)
    return VaR,ES

def units(value):
    scaled=F(value)*10**6
    assert scaled.denominator == 1
    return scaled.numerator

def mask_law(rates):
    assert len(rates)==3
    for v in rates: assert sum(v)==conditional_units
    result=[m*w for m,vs in zip(m_weights,rates) for w in vs]
    assert sum(result)==weighted_units and min(result)>=0
    return result

def triplet():
    a,b=sorted((rng.randrange(401),rng.randrange(401)))
    return a,b-a,400-b

n_laws=0
n_tail_deltas=0
for name,(source,family,hp) in labels.items():
    leafnames=('published',family+'_0',family+'_1')
    losses=[]
    for arm in arms:
        by_leaf=[]
        ref={ (int(x['regime']),x['access']):x for x in source['arms'][arm]['cases']}
        for regime in range(3):
            for phenotype in leafnames:
                if phenotype=='separated_1':
                    f = p/'hp_carry_sensitivity/checkpoints'/f'regime_{regime}-{arm}-{hp}.json.gz'
                else:
                    f = p/'annual_forecast_pair/checkpoints_certified'/f'regime_{regime}-{phenotype}-{arm}.json.gz'
                raw=f.read_bytes(); files.add(f)
                case=ref[(regime,phenotype)]
                assert sha256(raw).hexdigest()==case['checkpoint_sha256']
                check=json.loads(gzip.decompress(raw))
                tape=check['ledger']['daily_common']; end=tape[-1]
                assert check['status']=='complete' and len(tape)==253 and end['date']=='2020-12-30'
                nav=sum(F(end[field]) for field in ('settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd','marked_positions_usd'))
                assert nav==F(end['nav_usd'])==F(check['ledger']['nav_on_common_last_mark_usd'])
                loss=100000-nav
                assert loss==F(check['terminal_loss_usd'])==F(case['loss_usd'])
                by_leaf.append(units(loss))
        losses.append(by_leaf)
    gaps=[min(vec[3:6])-max(vec[:3]+vec[6:]) for vec in losses]
    assert min(gaps)>0
    diffs=[b-a for a,b in zip(losses[0][3:6],losses[1][3:6])]
    lo,hi=min(diffs),max(diffs)
    assert [units(v) for v in new[name]['difference_bounds_usd']]==[lo,hi]
    assert [units(new[name]['paired_differences_in_tail_usd'][a]) for a in leafnames]==diffs
    # Compare frozen reference probability with 95/99 entries in BOTH older summaries and new result
    refweights=mask_law([(200,100,100)]*3)
    for k in tails:
        level=str(1-F(k,3600))
        for arm,vec in zip(arms,losses):
            xs=tail(vec,refweights,k)
            for metric,tot in zip(('VaR','ES'),xs):
                assert tot==units(source['arms'][arm]['tail'][level][metric+'_usd'])==units(new[name]['reference_tail'][level][arm][metric])
    # Explicitly test the two new reported witnesses as well as an additional law with equal mask weights
    pure=[(400,0,0)]*3
    equal=[(400,0,0),(0,200,200),(400,0,0)]
    for target,rates in [(lo,pure),(hi,equal)]:
        w=mask_law(rates)
        for k in tails:
            ca,cb=[tail(x,w,k) for x in losses]
            assert all(y-x==target for x,y in zip(ca,cb))
    for target,law in zip((lo,hi),new[name]['witnesses']):
        w=mask_law([tuple(400*int(a==law['regime_access'][str(i)]) for a in leafnames) for i in range(3)])
        for k in tails:
            ca,cb=[tail(x,w,k) for x in losses]
            assert all(y-x==target for x,y in zip(ca,cb))
    # Includes exact quantile cutoffs, split atoms, unequal weights in each market regime and zero-mass paths
    rates=[[triplet() for _ in range(3)] for i in range(180)]
    for i in (0,1,2):
        for j in (0,1,2):
            if i==j: continue
            for b in (0,1,8,9,10,44,45,46,200,354,355,356,390,391,392,399,400):
                t=[0,0,0];t[i]=b;t[j]=400-b
                rates.append([triplet(),t,triplet()])
    non_equal=0
    for law in rates:
        w=mask_law(law)
        for k in tails:
            x,y=[tail(v,w,k) for v in losses]
            ds=[b-a for a,b in zip(x,y)]
            n_tail_deltas+=len(ds)
            assert all(lo<=d<=hi for d in ds)
            non_equal+=int(ds[0]!=ds[1])
    n_laws+=len(rates)
    print(name,'strict_tail_gaps_fixed_ml',*[dollars(F(g,10**6)) for g in gaps],
          'sharp_paired_bounds',*[dollars(F(d,10**6)) for d in (lo,hi)],
          'equal_mask_witness_upper',dollars(F(hi,10**6)),'nonidentical_VaR_and_ES_differences',non_equal)
print('distinct_books',len(files),'tested_laws_across_comparisons',n_laws,'tail_deltas',n_tail_deltas)
