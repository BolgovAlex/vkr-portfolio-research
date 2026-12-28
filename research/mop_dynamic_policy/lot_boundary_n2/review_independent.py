from collections import defaultdict, Counter
from decimal import Decimal as D, localcontext, Context, ROUND_CEILING, ROUND_FLOOR
from datetime import datetime
from fractions import Fraction as F
from pathlib import Path
import math, json, hashlib, sys
import pyarrow.parquet as pq
root=Path(sys.argv[1]).resolve()
hq_path=Path(sys.argv[2]).resolve()
hqc=(hq_path / 'lots.csv').read_bytes()
assert hashlib.sha256(hqc).hexdigest()=='336df061461e8e2104b0dd0037bca5bc7b23b4c5db883073552877b67820b9cf'
hqc=hqc.decode()
assert __debug__
N='research/mop_dynamic_policy/nominal_backtest/result.json'
A='research/data_foundation/s04/development_daily_paths.parquet'
S='research/stage_close/s04_causal/nominal_signal_marks.parquet'
P='research/stages/s04/joint_2020_r5/protocol.json'
for p,expected in [(N,'99873c97ceb3b88ba49b83c26ba9443a7ad805855af1d8bc84bc813a41ec0e9d'),(A,'e997e112023fa8bd402d964c39ed833775eb96c6ddcc4ff3c346d2526169574c'),(S,'262b3d0b4e4c7d841e4f290315a5fff1f7e18a58cb87854d17dd4f9efa772e4e'),(P,'e0560ae49f8c112903ed622962f9c7546f61a1df8e843d094a56266213d80d88')]:
 assert hashlib.sha256((root / p).read_bytes()).hexdigest()==expected,p
B=json.loads((root / N).read_bytes())['branches']
policy=json.loads((root / P).read_bytes()); fee=D(policy['commission_bps_per_side'])/10000; band=D(policy['limit_band'])
assert fee==D('0.0003') and band==D('.05')
labels=['historical_standard','boosted_standard','markowitz_standard']
dates=sorted({datetime.fromisoformat(d) for n in labels for d in B[n]['signals']})
assert len(dates)==12 and max(dates).year==2020
print('period',dates[0].date(), dates[-1].date())
daily=defaultdict(set)
for x in pq.read_table(root / A,columns=['date','signal_date','security_id','nominal_close_candidate_usd','basis_failure'], filters=[('date','in',dates)],use_threads=False).to_pylist():
 if x['signal_date']<=x['date'] and not x['basis_failure'] and x['nominal_close_candidate_usd'] is not None:
  daily[x['date'].date().isoformat(),x['security_id']].add(D(str(x['nominal_close_candidate_usd'])))
refs=defaultdict(set)
for x in pq.read_table(root / S,columns=['security_id','signal_date','close_nominal_candidate_usd'],filters=[('signal_date','in',dates),('nominal_mark_admitted','=',True)],use_threads=False).to_pylist():
 refs[x['signal_date'].date().isoformat(),x['security_id']].add(D(str(x['close_nominal_candidate_usd'])))
def packet(w, h, p, nav,cash):
 desired={i:int(nav*t/p[i])-h.get(i,0) for i,t in w.items()}
 sell=tuple((i,q,(p[i]*(1-band)).quantize(D('.01'),rounding=ROUND_CEILING)) for i,q in sorted(desired.items()) if q<0)
 buy=tuple((i,q,(p[i]*(1+band)).quantize(D('.01'),rounding=ROUND_FLOOR)) for i,q in sorted(desired.items()) if q>0)
 spent=sum(q*v*(1+fee) for _,q,v in buy)
 scale=min(D(1),cash/spent) if spent else D(1)
 return desired,spent,sell+tuple((i,int(q*scale),v) for i,q,v in buy if int(q*scale)>0)
def neighbors(boundary):
 j=float(boundary)
 left=math.nextafter(j,-math.inf) if F(str(j))>=boundary else j
 right=math.nextafter(j,math.inf) if F(str(j))<boundary else j
 assert F(str(left))<boundary<=F(str(right))
 return D(str(left)),D(str(right))
forecasts_path=root / 'research/mop_dynamic_policy/nominal_forecast_tape/result.json'
raw=forecasts_path.read_bytes()
assert hashlib.sha256(raw).hexdigest()=='4f5c5d5d46985fbc1a904326941790dad72a15374f266644cca5833857b3f05d'
forecasts=json.loads(raw)['signals']
out=[]; verify_first=[]; totals=Counter()
for n in labels:
 stat=Counter(); a=B[n]; assert a['order_policy']=='standard'
 sm={d:tuple((i,int(q),D(p)) for i,q,p in orders) for d,_,orders in a['submitted']}
 ledger={x['date']:x for x in a['daily']}
 first_threshold=None; first_near_any=None
 with localcontext(Context(prec=40)):
  for d, state in a['signals'].items():
   assert max(ledger)<= '2020-12-31'
   nav,cash=map(D,(state['nav_usd'],state['settled_cash_usd']))
   w={i:D(t) for i,t in state['targets'].items()}
   h={i:int(q) for i,q in state['positions'].items()}
   assert h.keys()<=w.keys()
   p={i:next(iter(daily[d,i] if i in h else refs[d,i])) for i in w}
   assert all(len(daily[d,i] if i in h else refs[d,i])==1 for i in w)
   assert sum(p[i]*q for i,q in h.items())==D(ledger[d]['marked_positions_usd'])
   source={i:0 for i in w}
   for fd,i,q,_,_ in a['fills']:
    if fd<=d:
     source[i]=source.get(i,0)+int(q)
   assert {i:q for i,q in source.items() if q}==h
   assert nav==cash+D(state['unsettled_sales_usd'])+D(state['dividend_receivables_usd'])+sum(p[i]*q for i,q in h.items())
   desired,res,orig=packet(w,h,p,nav,cash)
   assert orig==sm.get(d,())==tuple((i,int(q),D(p)) for i,q,p in state['full_local_orders'])
   stat['signals']+=1; stat['held']+=len(h); stat['targets']+=len(w)
   C=set(forecasts[d]['ids'])
   assert C|h.keys()==w.keys()
   stat['outside_new_law']+=len(h.keys()-C)
   current={i:D(h.get(i,0))*p[i]/nav for i in w}
   def admit(goal):
    g=sum(goal.values()); q=1-fee*sum(abs(goal[i]-current[i]) for i in goal)
    stock_cap=D('.1')*q; portfolio_cap=D('.8')*q; tol=D('1e-9')
    return g<=portfolio_cap+tol and all((v<=stock_cap+tol if i in C else v==0) for i,v in goal.items())
   assert admit(w)
   stat['exact_zero_weights']+=sum(q==0 for q in w.values())
   assert all(D(str(float(q))) == q for q in w.values())
   stat['sum_bound']+=sum(w.values())>=D('.8')
   stat['cash_binds']+=res>cash
   near=[]; any_near=[]
   for i,t in w.items():
    exact=F(nav)*F(t)/F(p[i]); q=h.get(i,0); delta=exact-q; old=int(exact)
    assert old-q==desired[i]
    if q and abs(delta)<F(4,10**13):
     order={k:z for k,z,_ in orig}.get(i,0)
     out.append((n,d,i,str(q),str(F(p[i])),str(delta),str(order)))
     stat['near_held']+=1
    for level in {old,old+1}:
     if level==0: continue
     bound=F(level)*F(p[i])/F(nav)
     fr=D(bound.numerator)/D(bound.denominator)
     edge=fr
     while int(nav*edge/p[i])>=level: edge=edge.next_minus()
     while int(nav*edge.next_plus()/p[i])<level: edge=edge.next_plus()
     dl,dr=edge,edge.next_plus()
     assert int(nav*dl/p[i])==level-1 and int(nav*dr/p[i])==level
     totals['decimal_early_boundary']+=F(dr)<bound
     totals['exact_decimal_rational']+=F(fr)==bound
     l,r=neighbors(bound)
     assert int(nav*l/p[i]) == level-1 and int(nav*r/p[i])==level
     newer=l if F(t)>=bound else r
     if newer==t: continue
     changed=w|{i:newer}
     d1,rs,b=packet(changed,h,p,nav,cash)
     dif=[(j,{k:v for k,v,_ in orig}.get(j,0),{k:v for k,v,_ in b}.get(j,0)) for j in w if {k:v for k,v,_ in orig}.get(j,0)!={k:v for k,v,_ in b}.get(j,0)]
     data=(abs(F(t)-F(newer)),i,q,p[i],t,newer,old,d1[i]+q,abs(exact-level),dif, sum(changed.values())<=1, str(res-cash),str(rs-cash))
     if admit(changed) and d1[i]!=desired[i]:
      typ='cash_masked' if not dif else 'other_only' if all(j!=i for j,_,_ in dif) else 'focal_plus_other' if len(dif)>1 else 'focal_only'
      stat[typ]+=1
     if dif and admit(changed):
      any_near.append(data)
      if abs(exact-level)<F(4,10**13): near.append(data)
   if near and first_threshold is None: first_threshold=(d,min(near),len(near))
   if any_near and first_near_any is None: first_near_any=(d,min(any_near),len(any_near))
  verify_first.append((n,first_threshold[0],first_threshold[1][1],str(first_threshold[1][4]),str(first_threshold[1][5]),first_threshold[1][-4]))
  print(n,dict(sorted(stat.items())),'FIRST SCALE',first_threshold,'FIRST ANY',first_near_any)
hdr=hqc.splitlines()[0]
computed=hdr+'\n'+'\n'.join(','.join(a) for a in out)+'\n'
assert computed==hqc, (set(computed.splitlines())^set(hqc.splitlines()))
print('67 exact HQ rows',hashlib.sha256(computed.encode()).hexdigest(),dict(totals))
assert verify_first==[('historical_standard','2020-01-31','CUSIP.713448108','0.04010203705994424','0.040102037059944286',[('CUSIP.713448108',-1,0)]),('boosted_standard','2020-04-30','CUSIP.92343V104','0.09296050187785941','0.09296050187785952',[('CUSIP.92343V104',-1,0)]),('markowitz_standard','2020-01-31','CUSIP.92343V104','0.07525606991089477','0.07525606991089476',[('CUSIP.92343V104',0,-1)])]
