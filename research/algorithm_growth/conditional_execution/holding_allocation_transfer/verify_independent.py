"""Независимая проверка второго переноса на опубликованных входах и лотах"""
import hashlib
import json
import math
import statistics
import sys
from collections import Counter
from fractions import Fraction as F
from itertools import combinations
from pathlib import Path

import numpy as np

stage = Path(sys.argv[1])
def read(name):
    return json.loads((stage / name).read_bytes())
def sha(name):
    return hashlib.sha256((stage / name).read_bytes()).hexdigest()
def close(a, b, tol=2e-12):
    assert np.allclose(a, b, rtol=0, atol=tol), (a, b)

p, data, result = (read(n) for n in ('protocol.json', 'input.json', 'result.json'))
assert sha('protocol.json') == result['protocol_sha256'] == '789e6757958acc667c4211ba06c94eeb354177825ebbc1f6bd22864904de77b1'
assert sha('input.json') == result['input_sha256'] == 'e4af7d705ea66d44138835bb065bac7d15dafff8c38ebac8577140f521ff0ca0'
assert sha('law.npz') == data['law_sha256'] == result['law_sha256'] == '4d8353a5880348925d54fec9e22749796d655a4e5f30a0dbff572405449baa8d'
assert data['archive_sha256'] == p['source_archive_sha256'] and p['signal'] == data['signal'] and p['execution'] == data['execution']
rows = data['orders']
ids = [r['security_id'] for r in rows]
original = [r['quantity'] for r in rows]
marks = [F(r['mark_usd']) for r in rows]
limits = [F(r['limit_usd']) for r in rows]
fee = F(data['fee_bps'], 10000)
capital = F(data['capital_usd'])
usds = [x*(1+fee) for x in limits]
uniform = [3*q//4 for q in original]
peak = max(a*b for a,b in zip(uniform, marks))
caps = [min(n, peak//m) for n,m in zip(original,marks)]
assert dict(zip(ids,caps)) == result['common_lot_caps']
cand = [result['portfolio_orders']['sample_covariance']['lots'].get(k,0) for k in ids]
assert all(type(q) is int for q in cand) and len(set(ids)) == len(cand) == 236
assert uniform != cand
target = F(p['marked_budget_usd'])
quantities = {'uniform': uniform, 'sample_covariance': cand}
ledger = {}
for key, q in quantities.items():
    names = {name:n for name,n in zip(ids,q) if n>0}
    marked = sum(n*m for n,m in zip(q,marks))
    total = sum(n*u for n,u in zip(q,limits))
    rec = result['portfolio_orders'][key]
    assert all(0<=n<=mx for n,mx in zip(q,caps))
    assert rec['lots'] == names and F(rec['marked_usd']) == marked
    assert F(rec['required_usd']) == total*(1+fee) <= capital
    assert F(rec['fee_usd']) == total*fee and F(rec['limit_notional_usd']) == total
    assert F(rec['unspent_settled_cash_usd']) == capital-total*(1+fee)
    assert 0 <= target-marked <= target*F(p['maximum_relative_marked_gap'])
    ledger[key] = {'names': len(names), 'shares':sum(q), 'mark':float(marked),'turnover_at_limit':float(total),'fee':float(total*fee),'cash_after':float(capital-total*(1+fee))}
law=np.load(stage/'law.npz')['block_returns']
assert law.shape == (232, 236)
cfg=data['scenario']
blocks=cfg['horizon_sessions']//cfg['block_sessions']
s=cfg['evaluation_seed_native']+p['evaluation_seed_offset']
assert result['evaluation_seed']==s and blocks==12
n=p['evaluation_paths']
chunk=cfg['chunk_paths']
chunks=[]
for batch,start in enumerate(range(0,n,chunk)):
    ix=np.random.Generator(np.random.PCG64(s+batch)).integers(0,232,(min(chunk,n-start),blocks))
    chunks.append(np.prod((1+law)[ix],axis=1)-1)
paths=np.concatenate(chunks)
prob=F(99,100)
tail=F(n)*(1-prob)
cov=np.cov(law.T)
cont=np.array(result['optimization']['continuous_shares'])
x=cont*np.array(marks,float)/float(target)
cap=np.array(caps)*np.array(marks,float)/float(target)
close(x.sum(),1)
assert (x>=-1e-12).all() and (x<=cap+1e-12).all()
gradient=cov@x
remaining=1
lower=0.
for j in np.argsort(gradient):
    dx=min(remaining,cap[j])
    lower+=dx*gradient[j]
    remaining-=dx
    if remaining<=1e-14: break
gap=float(gradient@x-lower)
assert abs(gap)<=result['optimization']['first_order_gap_tolerance']
close(gap,result['optimization']['first_order_gap'])

# Восстановить опубликованные лоты через достижимые суммы в центах
# При нескольких решениях предпочитать ранний выпуск в порядке остатков и имен
floor = np.floor(cont).astype(int)
left_cents = (target - sum(int(q) * m for q, m in zip(floor, marks))) * 100
assert left_cents.denominator == 1
left_cents = int(left_cents)
indices = sorted((i for i,v in enumerate(cont) if v > floor[i] and 100*marks[i] <= left_cents),
                 key=lambda i:(floor[i] - cont[i], ids[i]))
assert all((marks[i]*100).denominator == 1 for i in indices)
suffix = np.zeros((len(indices)+1, left_cents+1), dtype=bool)
suffix[-1,0] = True
for offset in range(len(indices)-1,-1,-1):
    tick = int(marks[indices[offset]] * 100)
    suffix[offset] = suffix[offset+1]
    suffix[offset,tick:] |= suffix[offset+1,:-tick]
rest = int(np.flatnonzero(suffix[0])[-1])
max_tick = rest
for offset,i in enumerate(indices):
    tick = int(marks[i]*100)
    if rest >= tick and suffix[offset+1,rest-tick]:
        floor[i] += 1
        rest -= tick
assert rest == 0 and floor.tolist() == cand
rounded = {'matched_lots':len(cand),'eligible_for_rounding_up':len(indices),
           'budget_floor_residual_cents':left_cents,'maximum_reachable_cents':max_tick}

def evaluate(q):
    w=np.array([float(n*m/capital) for n,m in zip(q,marks)])
    paid=np.array([float(n*d/capital) for n,d in zip(q,usds)])
    cost=paid-w
    numer=-paths*w
    loss=np.zeros(n)
    for _ in range(20):
        active=numer + loss[:,None]*cost > 0
        next_loss=np.sum(np.where(active,numer,0),axis=1)/(1-active@cost)
        if np.max(np.abs(next_loss-loss))<2e-15:
            break
        loss=next_loss
    else: raise AssertionError('Не сошлась проверка оптимальной маски')
    residual=np.maximum(numer+.1*cost,0).sum(axis=1)-.1
    assert np.min(np.abs(residual))>1e-12
    strict=int((residual>0).sum())
    desc=np.sort(next_loss)[::-1]
    nw=tail.numerator//tail.denominator
    es=float((desc[:nw].sum()+float(tail-nw)*desc[nw])/float(tail))
    var=float(desc[math.ceil(tail)-1])
    logs=np.log1p((paths*w-cost).sum(axis=1))
    return {'es':es,'var':var,'strict':strict,'hhi':float(np.square(w/w.sum()).sum()),'max_weight':float(w.max()),'expected_net':float(np.expm1(logs).mean())},logs
def compare(ref,alt):
    dif=alt[1]-ref[1]
    d=n-1
    z=statistics.NormalDist().inv_cdf(.975)
    critical=z+(z**3+z)/(4*d)+(5*z**5+16*z**3+3*z)/(96*d*d)+(3*z**7+19*z**5+17*z**3-15*z)/(384*d**3)
    m=statistics.fmean(dif)
    r=critical*statistics.stdev(dif)/math.sqrt(n)
    return {'es99_reduction':ref[0]['es']-alt[0]['es'],'mean_paired_net_log_delta':m,'mc95_paired_net_log_interval':[m-r,m+r]}
def compare_ref(calc,r):
    for k,v in calc.items(): close(v,r[k])
assessed={k:evaluate(q) for k,q in quantities.items()}
for k,(m,_) in assessed.items():
    r=result['evaluation'][k]
    for a,b in [('es','es'),('var','var'),('strict','paths_strictly_above_budget')]: close(m[a],r['envelope_post'][b])
    assert m['strict']==r['strict_exceedance_paths_certified'] and r['borderline_paths']==0
    close(m['hhi'],r['risky_sleeve_hhi'])
    close(m['max_weight'],r['largest_name_nav_fraction'])
    close(m['expected_net'],r['expected_net_return_full_execution'])
native=compare(assessed['uniform'],assessed['sample_covariance'])
contrasts={'integer_orders':native}
for key, exposure in [('same_marked_budget', target),('marked_fraction_as_2019', capital*F(p['comparison_exposure_nav_fraction']))]:
    res=[]
    for brand,q in quantities.items():
        eq=sum(n*m for n,m in zip(q,marks))
        res.append(evaluate([n*exposure/eq for n in q]))
    contrasts[key]=compare(*res)
for k,v in contrasts.items(): compare_ref(v,result['paired_comparisons'][k])
sp=[q*m for q,m in zip(cand,marks)]
ratio=[v/m for v,m in zip(usds,marks)]
matches=((i,j) for i,j in combinations(sorted(range(len(ids)),key=ids.__getitem__),2)
         if sp[i] and sp[j] and sp[i]!=sp[j] and ratio[i]==ratio[j] and sp[i]<=caps[j]*marks[j] and sp[j]<=caps[i]*marks[i])
pair=next(matches,None)
# Сопоставить область поиска положительных позиций с полным списком выпусков
pair_counts = Counter()
for i,j in combinations(range(len(ids)),2):
    if sp[i] == sp[j] or ratio[i] != ratio[j] or sp[i] > caps[j]*marks[j] or sp[j] > caps[i]*marks[i]:
        continue
    pair_counts['two_positive' if min(sp[i],sp[j])>0 else 'one_zero'] += 1
cr=result['concentration_control']
assert (cr is None)==(pair is None)
if pair:
    i,j=pair
    assert cr['names']==[ids[i],ids[j]]
    mixed=sp.copy()
    mixed[i],mixed[j]=mixed[j],mixed[i]
    assert sorted(mixed)==sorted(sp)
    assert sum(v*r for v,r in zip(mixed,ratio)) == sum(v*r for v,r in zip(sp,ratio))
    swaps=evaluate([v/m for v,m in zip(mixed,marks)])
    close(swaps[0]['es'],cr['metrics']['envelope_post']['es'])
    close(swaps[0]['hhi'],assessed['sample_covariance'][0]['hhi'])
    diff=compare(assessed['sample_covariance'],swaps)
    compare_ref(diff,cr['swapped_against_optimized'])
else: diff=None
gate=all(c['es99_reduction']>0 and c['mean_paired_net_log_delta']>=0 for c in contrasts.values()) and assessed['sample_covariance'][0]['strict']<=n*F(1,100)
strong=gate and all(c['mc95_paired_net_log_interval'][0]>=0 for c in contrasts.values())
assert gate==result['transfer_point_passes'] and strong==result['transfer_with_mc95_passes']
print(json.dumps({'result_sha256':sha('result.json'),'ledger':ledger,'evaluation':{k:v[0] for k,v in assessed.items()},'paired_comparisons':contrasts,'rounding':rounded,'matching_pairs':{'both_in_package':pair_counts['two_positive'],'one_outside_package':pair_counts['one_zero']},'exact_swap':cr['names'] if cr else None,'swap_contrast':diff,'continuous_optimality_gap':gap,'point_gate':gate,'mc95_gate':strong},indent=2))
