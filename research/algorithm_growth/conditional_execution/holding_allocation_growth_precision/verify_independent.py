from pathlib import Path
import json
from fractions import Fraction as F
from hashlib import sha256
from math import fsum,sqrt
import numpy as np
from scipy.special import stdtrit
from threadpoolctl import threadpool_limits
from sys import argv

stage=Path(argv[1]).resolve()
p2=stage.parent/'holding_allocation_growth_floor'; source=stage.parent/'holding_allocation_transfer'
data=lambda p:json.loads(p.read_bytes())
hashfile=lambda p:sha256(p.read_bytes()).hexdigest()
serial=lambda x:sha256(json.dumps(x,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def equal(x,y):np.testing.assert_allclose(x,y,rtol=0,atol=2e-13)
protocol=data(stage/'protocol.json'); outcome=data(stage/'result.json')
assert hashfile(stage/'result.json')=='9f8b410180f0b13d7f307e2f06241a98bc63634e037af4a587cfd909e523b15c'
assert hashfile(stage/'protocol.json')==outcome['protocol_sha256']=='57a25409dae66528afcc6f1474e769aeea8c72f20d79bba8461f8acae3458c5f'
for key,p in [('p2_result_sha256',p2/'result.json'),('p2_protocol_sha256',p2/'protocol.json'),('p2_input_checksums_sha256',p2/'input_checksums.json'),('input_sha256',source/'input.json'),('law_sha256',source/'law.npz')]:
    assert hashfile(p)==protocol[key]
    if key in outcome:assert outcome[key]==protocol[key]
p2out=data(p2/'result.json'); p2_setup=data(p2/'protocol.json'); old=next(c for c in p2out['cases'] if c['id']=='mar2017')
assert not p2out['transition_to_money_path_replay'] and outcome['p2_transition_to_money_path_replay'] is False
assert [k for k,v in old['conditions'].items() if not v]==['lower_mc95_growth_nonnegative']
assert [c['id'] for c in p2out['cases'] if not c['qualifies']]==['mar2017']
inp=data(source/'input.json'); law=np.load(source/'law.npz')['block_returns']
assert inp['signal']==protocol['signal']==outcome['signal'] and inp['execution']==protocol['execution']==outcome['execution']
assert tuple(law.shape)==(232,236) and np.min(law)>-1 and np.isfinite(law).all()
sample=protocol['sample']; s=inp['scenario']; assert s['horizon_sessions']//s['block_sessions']==12
names=[o['security_id'] for o in inp['orders']]; assert len(names)==len(set(names))==236
q0=[int(o['quantity']) for o in inp['orders']]; mark=[F(o['mark_usd']) for o in inp['orders']]; limit=[F(o['limit_usd']) for o in inp['orders']]
nav=F(inp['capital_usd']); assert nav==F(inp['settled_cash_usd'])==100000
fee_rate=F(inp['fee_bps'],10000); assert fee_rate==F(3,10000)
base=[3*q//4 for q in q0]; B=sum(q*m for q,m in zip(base,mark)); assert B==F(4299995,100)
biggest=max(q*m for q,m in zip(base,mark)); caps=[min(n,biggest//m) for n,m in zip(q0,mark)]
opt=old['growth_floor_optimization']; assert list(map(opt['lot_caps'].__getitem__,names))==caps
chosen=next(x for x in opt['rounding']['candidates'] if x['mix_fraction']==opt['rounding']['selected_mix_fraction'])
ref='uniform'; cand='sample_covariance_with_growth_floor'; portfolios={}
for key,expected in ((ref,base),(cand,chosen['lots'])):
 pm=old['packages'][key]; pos=pm['positive_lots']; h=serial(pos)
 assert h==protocol['positive_lots_sha256'][key]==outcome['execution_receipts'][key]['positive_lots_sha256']
 assert set(pos)<=set(names) and all(type(x) is int and x>0 for x in pos.values())
 lots=[pos.get(i,0) for i in names]; assert lots==expected and all(0<=q<=c for q,c in zip(lots,caps))
 prices=[q*m for q,m in zip(lots,mark)]; trans=[q*l*(1+fee_rate)-v for q,l,v in zip(lots,limit,prices)]
 notional=sum(q*l for q,l in zip(lots,limit)); fee=notional*fee_rate; reserve=notional+fee; cash=nav-reserve
 assert sum(prices)==B and reserve<=nav and sum(trans)==reserve-B
 values=(B,notional,fee,sum(trans),reserve,cash)
 assert values==tuple(F(outcome['execution_receipts'][key][k]) for k in ('marked_usd','limit_notional_usd','fee_usd','transition_cost_usd','reserved_usd','settled_cash_remaining_usd'))
 assert (B,notional,fee,reserve,cash)==tuple(F(pm[k]) for k in ('marked_usd','limit_notional_usd','fee_usd','cash_reserved_usd','settled_cash_remaining_usd'))
 ids=np.nonzero(lots)[0]; weights=np.array([float(prices[i]/nav) for i in ids]); costs=np.array([float(trans[i]/nav) for i in ids])
 portfolios[key]=(ids,weights,costs,float(cash/nav))
 assert np.min(costs)>0 and costs.sum()<1
 print(key,h,'positive names/lots',len(pos),sum(lots),'marked/fees/cash',float(B),float(fee),float(cash),flush=True)
seeds=list(range(4021169,4021425)); assert len(seeds)==sample['chunks']==256 and sample['paths']==65536
assert serial(seeds)==sample['seed_schedule_sha256']==outcome['seed_schedule_sha256']
oldseeds={s['selection_seed']}|set(range(old['evaluation_seed'],old['evaluation_seed']+16))
assert not oldseeds.intersection(seeds)
def draws(seed,n):return np.random.Generator(np.random.PCG64(seed)).integers(0,232,(n,12),dtype=np.int64)
oldids=set()
for seed in oldseeds:
 for row in draws(seed,768 if seed==s['selection_seed'] else 256):oldids.add(row.tobytes())
frozen=sha256(); matched=0; residue=0; min_margin=1; path_parts={k:([],[]) for k in portfolios}; newids=set()
with threadpool_limits(1):
 for seed in seeds:
    starts=draws(seed,256); frozen.update(starts.astype('<i8').tobytes()); keys={row.tobytes() for row in starts};matched+=len(oldids&keys);newids.update(keys)
    # Independent arithmetic: direct multiplication of 12 gross returns
    gross=np.ones((256,law.shape[1]))
    for j in range(12):gross*=1+law[starts[:,j]]
    for key,(ids,weights,costs,cash) in portfolios.items():
     payoff=gross[:,ids]; W=cash+payoff@weights
     assert np.min(W)>0
     a=(1-payoff)*weights
     # Sort the ratios a_i/c_i. The maximizer of sum(a_i f_i)/(1-sum(c_i f_i)) includes an ordered prefix.
     order=np.argsort(-(a/costs),axis=1); numer=np.take_along_axis(a,order,axis=1).cumsum(1); denominator=1-costs[order].cumsum(1)
     best=np.maximum(0,(numer/denominator).max(1))
     # Root certificate for each of 2 × 65536 maximizing vertices. A positive denominator yields a unique root.
     rfun=np.maximum(0,a+best[:,None]*costs).sum(1)-best
     residue=max(residue,float(abs(rfun).max()))
     sign=np.maximum(0,a+.1*costs).sum(1)-.1
     min_margin=min(min_margin,float(np.abs(sign).min()))
     assert np.array_equal(sign>0,best>.1)
     path_parts[key][0].append(np.log(W));path_parts[key][1].append(best)
assert matched==0 and len(newids)==65536 and frozen.hexdigest()==outcome['block_starts_le_i64_sha256'] and residue<1e-13 and min_margin>1e-12
logs={k:np.concatenate(v[0]) for k,v in path_parts.items()}; sup={k:np.concatenate(v[1]) for k,v in path_parts.items()}
print('draw digest',frozen.hexdigest(),'no reused path among 65536','max root residual',residue,'minimum threshold distance',min_margin)
def verify(start,n,expected):
 sl=slice(start,start+n); values={}
 for k in portfolios:
    worst=sorted(sup[k][sl],reverse=True); mass=F(n,100); whole=int(mass)
    es=(fsum(worst[:whole])+float(mass-whole)*worst[whole])/float(mass)
    count=sum(x>.1 for x in worst); mean=fsum(logs[k][sl])/n; p=expected['packages'][k]
    assert count==p['strict_exceedance_paths_certified'] and p['borderline_paths']==0 and p['risk_gate_passed']==(F(count,n)<=F(1,100))
    equal((es,mean,count/n),(p['envelope_post']['es'],p['mean_net_log_full_execution'],p['strict_exceedance_probability']))
    values[k]=(es,count)
 paired=logs[cand][sl]-logs[ref][sl]; mean=fsum(paired)/n
 half=stdtrit(n-1,.975)*sqrt(fsum((x-mean)**2 for x in paired)/(n*(n-1)))
 r=expected['comparison']; lo,hi=mean-half,mean+half; de=values[ref][0]-values[cand][0]
 equal([de,mean,lo,hi],[r['es99_reduction'],r['mean_paired_net_log_delta'],*r['mc95_paired_net_log_interval']])
 print(start,n,values,'d_es,d_log,lo,hi',de,mean,lo,hi,flush=True)
 return lo>0,de>0,F(values[cand][1],n)<=F(1,100)
assert len(outcome['diagnostic_blocks'])==4
for i,d in enumerate(outcome['diagnostic_blocks']):
 assert d['paths']==16384 and d['first_seed']==seeds[i*64] and d['last_seed']==seeds[(i+1)*64-1]
 verify(i*16384,16384,d)
g,e,r=verify(0,65536,outcome['full_new_sample']);assert g and e and r
assert {'lower_mc95_growth_positive':g,'es99_improves':e,'risk_gate_passed':r}==outcome['conditions']
assert outcome['conditional_precision_supports_short_cash_test'] is True
print('result digest',hashfile(stage/'result.json'))
