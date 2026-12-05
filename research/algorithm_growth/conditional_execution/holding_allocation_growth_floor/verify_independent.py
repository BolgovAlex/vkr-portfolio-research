from pathlib import Path
from fractions import Fraction as F
from decimal import Decimal as D
from hashlib import sha256
import json
import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

stage=Path.cwd()
out=json.loads((stage/'result.json').read_bytes())
proto=json.loads((stage/'protocol.json').read_bytes())
checksum=json.loads((stage/'input_checksums.json').read_bytes())
np.seterr(all='raise')
typename='sample_covariance_with_growth_floor'
close=lambda actual, expected, tol=2e-13: np.testing.assert_allclose(actual,expected,atol=tol,rtol=0)
def read(p):return json.loads(p.read_bytes())
def arrays(p):return np.asarray([float(x) for x in p])
def terminal(law,seed,n):
    idx=np.random.Generator(np.random.PCG64(seed)).integers(0,len(law),(n,12))
    # Multiplication of 12 gross block returns, without the production log/expm1 functions
    gross=np.ones((n,law.shape[1]))
    for k in range(12):gross*=1+law[idx[:,k]]
    return gross
def rounding(w, mark, cap, dollar, names):
    capmark=[m*c for m,c in zip(mark,cap)]
    marked=[max(F(0),min(top,F(str(a))*dollar)) for a,top in zip(w,capmark)]
    residual=dollar-sum(marked)
    for i in sorted(range(len(mark)),key=lambda i:(-marked[i],i)):
        if residual==0:break
        delta=min(residual,capmark[i]-marked[i]) if residual>0 else max(residual,-marked[i])
        marked[i]+=delta
        residual-=delta
    assert residual==0
    shares=[x/y for x,y in zip(marked,mark)]
    lower=[x.numerator//x.denominator for x in shares]
    room=(dollar-sum(m*q for m,q in zip(mark,lower)))*100
    assert room.denominator==1
    max_c=int(room)
    sort_ids=sorted((i for i,s in enumerate(shares) if s%1 and mark[i]*100<=max_c),key=lambda i:(-(shares[i]%1),names[i]))
    # Boolean suffix DP in cents verifies reachability and priority at equal cash
    possible=np.zeros((len(sort_ids)+1,max_c+1),dtype=bool)
    possible[-1,0]=True
    for i in range(len(sort_ids)-1,-1,-1):
        cost=int(mark[sort_ids[i]]*100)
        possible[i]=possible[i+1]
        possible[i,cost:]|=possible[i+1,:-cost]
    best=int(np.nonzero(possible[0])[0][-1])
    for k,i in enumerate(sort_ids):
        cost=int(mark[i]*100)
        if cost<=best and possible[k+1,best-cost]:
            lower[i]+=1;best-=cost
    assert best==0
    return lower
def score(gross, lots, mark, pay, nav, bound):
    w=arrays([q*m/nav for q,m in zip(lots,mark)])
    mcost=arrays([q*(v-m)/nav for q,m,v in zip(lots,mark,pay)])
    terminal_cash=float(1-sum(q*p/nav for q,p in zip(lots,pay)))
    wealth=terminal_cash+gross@w
    # Descending order of marginal gain/cost yields a worst vertex among ordered prefixes
    active=np.nonzero(w)[0]; loss=(1-gross[:,active])*w[active]
    assert (mcost[active]>0).all() and mcost.sum()<1
    order=np.argsort(-(loss/mcost[active]),axis=1)
    num=np.take_along_axis(loss,order,axis=1).cumsum(axis=1)
    den=1-mcost[active][order].cumsum(axis=1)
    sup=np.maximum(0,(num/den).max(axis=1))
    assert np.min(np.abs(sup-bound))>1e-12
    # 4096 observations: top 40 complete + 0.96 of observation 41
    tail=np.sort(sup)[-41:]
    es=(tail[1:].sum()+.96*tail[0])/40.96
    return {'es':es,'n':int((sup>bound).sum()),'returns':wealth-1,'log':np.log(wealth),'hhi':(w**2).sum()/w.sum()**2,'max':w.max(),'cost':mcost.sum(),'cash':terminal_cash,'var':tail[0]}

with threadpool_limits(limits=1):
 for c in out['cases']:
    tag=c['id']
    inp=stage/(tag+'.json') if tag!='mar2017' else stage.parent/'holding_allocation_transfer/input.json'
    lf=stage/(tag+'_law.npz') if tag!='mar2017' else inp.with_name('law.npz')
    assert checksum[tag]=={'inputs':sha256(inp.read_bytes()).hexdigest(),'law':sha256(lf.read_bytes()).hexdigest()}
    d=read(inp); law=np.load(lf)['block_returns']; names=[r['security_id'] for r in d['orders']]; n=len(names)
    mark=[F(r['mark_usd']) for r in d['orders']]; lim=[F(r['limit_usd']) for r in d['orders']]
    nav=F(d['capital_usd']); fee=F(d['fee_bps'],10000); pay=[p*(1+fee) for p in lim]
    raw=[r['quantity'] for r in d['orders']]; baseline=[3*q//4 for q in raw]
    sleeve=F(d['baseline_marked_budget_usd']); assert sleeve==sum(q*m for q,m in zip(baseline,mark))
    tops=max(q*m for q,m in zip(baseline,mark)); cap=[min(q,tops//m) for q,m in zip(raw,mark)]
    opt=c['growth_floor_optimization']; cert=opt['continuous']
    assert list(map(opt['lot_caps'].__getitem__,names))==cap
    w=arrays(cert['weights']); base_w=arrays([q*m/sleeve for q,m in zip(baseline,mark)])
    u=arrays([min(F(1),q*m/sleeve) for q,m in zip(cap,mark)])
    assert np.min(w)>=-1e-15 and np.max(w-u)<=1e-15 and abs(sum(w)-1)<1e-13
    center=law-law.mean(axis=0); cov=center.T@center/(len(law)-1)
    scale=float(abs(cov).max())
    design=terminal(law,d['scenario']['selection_seed'],768)
    scenarios=(design-arrays([a/m for a,m in zip(pay,mark)]))*float(sleeve/nav)
    B=1+scenarios@base_w
    change=scenarios@(w-base_w); W=B+change
    delta=np.log1p(change/B).mean(); close(delta,cert['design_growth_gap']); assert delta>=-1e-12
    f=w@cov@w; grad=2*cov@w; growthgrad=(scenarios/W[:,None]).mean(0)
    lam=cert['growth_multiplier']; assert lam>=0
    grad-=lam*growthgrad
    ids=np.argsort(grad); k=np.searchsorted(u[ids].cumsum(),1-1e-15); threshold=grad[ids[k]]
    linear_lower=threshold+np.minimum(grad-threshold,0)@u
    lower=f-lam*max(0,delta)+linear_lower-grad@w
    close(f,cert['variance']); close(lower,cert['variance_lower_bound']);assert f-lower<=scale*1e-7
    choose=opt['rounding']; r_candidates=[]
    for row in choose['candidates']:
        frac=row['mix_fraction']; lots=rounding(frac*w+(1-frac)*base_w,mark,cap,sleeve,names) if frac else baseline
        assert lots==row['lots']
        spent=sum(q*m for q,m in zip(lots,mark)); assert spent==F(row['marked_notional'])
        actualw=arrays([q*m/sleeve for q,m in zip(lots,mark)])
        dlog=np.log1p((scenarios@(actualw-base_w))/B).mean(); variance=actualw@cov@actualw
        close(dlog,row['design_growth_gap']); close(variance,row['variance'])
        good=all(0<=q<=v for q,v in zip(lots,cap)) and 0<=sleeve-spent<=sleeve/1000 and dlog>=0
        assert bool(good)==row['feasible']
        if good:r_candidates.append((variance,-dlog,frac,lots))
    selected=min(r_candidates); assert selected[2]==choose['selected_mix_fraction']
    sc=d['scenario']; eseed=sc['evaluation_seed_native']+3000000
    assert eseed==c['evaluation_seed'] and c['evaluation_paths']==4096
    evaluation=np.concatenate([terminal(law,eseed+j,256) for j in range(16)])
    res={}; norm={}
    for name,receipt in c['packages'].items():
        lots=[receipt['positive_lots'].get(i,0) for i in names]
        if name==typename:assert lots==selected[3]
        if name=='uniform':assert lots==baseline
        spent=sum(q*m for q,m in zip(lots,mark)); order=sum(q*m for q,m in zip(lots,lim)); payment=sum(q*m for q,m in zip(lots,pay))
        assert (spent,order,order*fee,payment,nav-payment)==tuple(F(receipt[k]) for k in ('marked_usd','limit_notional_usd','fee_usd','cash_reserved_usd','settled_cash_remaining_usd'))
        assert all(0<=q<=b for q,b in zip(lots,cap)) and payment<=nav
        dlog=np.log(float(1-payment/nav)+design@arrays([q*m/nav for q,m in zip(lots,mark)])).mean()
        close(dlog,receipt['design_mean_net_log'])
        s=res[name]=score(evaluation,lots,mark,pay,nav,.10)
        norm[name]=s if spent==sleeve else score(evaluation,[q*sleeve/spent for q in lots],mark,pay,nav,.10)
        mr=c['metrics'][name]; assert s['n']==mr['strict_exceedance_paths_certified']; close([s['es'],s['var'],s['max'],s['hhi'],s['cost'],s['returns'].mean()],[mr['envelope_post']['es'],mr['envelope_post']['var'],mr['largest_name_nav_fraction'],mr['risky_sleeve_hhi'],mr['transition_cost_NAV_fraction'],mr['expected_net_return_full_execution']])
    for name in ('uniform','sample_covariance'):
      for kind, metrics in [('integer_orders',res),('same_marked_budget',norm)]:
        s,r=metrics[typename],metrics[name]; paired=s['log']-r['log']; avg=paired.mean(); half=t.isf(.025,len(paired)-1)*np.sqrt(((paired-avg)**2).sum()/(len(paired)*(len(paired)-1)))
        comparison=c['comparisons'][name][kind]; close([r['es']-s['es'],avg,avg-half,avg+half],[comparison['es99_reduction'],comparison['mean_paired_net_log_delta'],*comparison['mc95_paired_net_log_interval']])
    ures=c['comparisons']['uniform']; ur=[ures['integer_orders'],ures['same_marked_budget']]
    qualify=(selected[3]!=baseline and res[typename]['n']<=40 and all(v['es99_reduction']>0 and v['mc95_paired_net_log_interval'][0]>=0 for v in ur)); assert qualify==c['qualifies']
    print(tag,'risk',res[typename]['n'],'ES',res['uniform']['es'],res[typename]['es'],'delta(95%)',ur[0]['mean_paired_net_log_delta'],ur[0]['mc95_paired_net_log_interval'],'cert',f-lower,'iter',cert['iterations'],'mix',selected[2],'qualifies',qualify,flush=True)
assert out['transition_to_money_path_replay']==all(c['qualifies'] for c in out['cases'])
print('input and result digest',sha256((stage/'result.json').read_bytes()).hexdigest())
