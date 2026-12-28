"""Reconstruct P4 books from the source tape. No P4 or legacy accounting/order/evaluation functions are called."""
from pathlib import Path
import json
from decimal import Decimal as D, getcontext, ROUND_FLOOR
from hashlib import sha256
from collections import defaultdict,Counter
from datetime import date
from sys import argv
import numpy as np
import pandas as pd
import replay as annual
getcontext().prec=50
stage=Path(argv[1]); archive=Path.cwd()
read=lambda p:json.loads(p.read_bytes()); sha=lambda p:sha256(p.read_bytes()).hexdigest()
data=read(stage/'result.json'); plan=read(stage/'protocol.json')
assert sha(stage/'result.json')=='3fa9820c9ef80aff89b6e80c34893f52f3140be7ba68011a2cf9176548546496'
assert sha(stage/'protocol.json')==data['protocol_sha256']=='9ef97a875affb0e7883e1488f0c136853446705a0b6bb15a745d786fad4e9bf1'
p3=stage.parent/'holding_allocation_growth_precision/result.json'; assert sha(p3)==data['prerequisite_result_sha256'] and read(p3)['conditional_precision_supports_short_cash_test']
assert data['status']=='complete' and not data['stops']
inputs=data['source']; dt=date.fromisoformat; days=list(map(dt,inputs['calendar'])); pair={dt(k):dt(v) for k,v in inputs['execution_pairs'].items()}
first,second=sorted(pair); assert (first,pair[first],second,pair[second])==tuple(map(dt,('2020-12-31','2021-01-04','2021-01-29','2021-02-01')))
fee=D(plan['fee_bps'])/10000; initial=D(plan['starting_nav_usd']); maxfrac=D(plan['target_equity_cap']); assert (fee,initial,maxfrac)==(D('.0003'),D(100000),D('.20'))
# Reuse only the immutable raw nominal tape and its published corporate-action amendments
rule=read(archive/'research/stages/s06/scenarios/protocol.json')
tape, windows, rights_module, src=annual.native_inputs(first,date(2021,12,31),rule)
rawmarks, events, signals, clocks, release, quote, halts, traded, universe, files=tape
assert list(d for d in clocks if d<=days[-1])==days and len(days)==21
assert len(set(days))==21 and days==sorted(days)
pricespec=read(annual.HERE/'price_protocol.json'); bench=archive/pricespec['benchmark']; assert sha(bench)==inputs['benchmark_sha256']
benchpd=pd.read_csv(bench,parse_dates=['date']).set_index('date').adjusted_close
cal=read(annual.HERE/'calibration.json'); assert sha(annual.HERE/'calibration.json')==inputs['market_calibration_sha256']; level=cal['regimes'][1]['levels']
spot=lambda day:float(benchpd[pd.Timestamp(day)])
scale={d:level[i]/(spot(d)/spot(days[0])) for i,d in enumerate(days)}
def price(x,day):return D(str(float(np.round(float(x)*scale[day],2)))) if scale[day]!=1 else D(str(x))
def quote_raw(day,sym):return price(rawmarks.at[(pd.Timestamp(day),sym),'nominal_close_candidate_usd'],day)
def sigprice(day,sym):return price(signalframes[day].at[sym,'close_nominal_candidate_usd'],day)
signalframes={day:f.set_index('security_id') for day,f in signals.items() if day in pair}
a=data['first_admission']; assert a['status']=='admitted'; orig={i:(int(q),D(p)) for i,q,p in a['native_orders']}; names=[o['security_id'] for o in a['names']]
assert len(names)==len(set(names))==len(orig)==63 and len(windows[first][0])==len(windows[second][0])==334
uniform={k:3*orig[k][0]//4 for k in names}; marks={k:sigprice(first,k) for k in names}; budget=sum(uniform[k]*marks[k] for k in names)
limits={k:(marks[k]*D('1.05')).quantize(D('.01'),rounding=ROUND_FLOOR) for k in names}
# Independent FQ integer generator for the native equal target over all 334 eligible names
raw_target_weight=D(a['native_target_weight_sum'])/334
assert D(0)<raw_target_weight*334<=maxfrac
recreate={k:(int(initial*raw_target_weight/sigprice(first,k)),(sigprice(first,k)*D('1.05')).quantize(D('.01'),rounding=ROUND_FLOOR)) for k in windows[first][0]}
assert {k:v for k,v in recreate.items() if v[0]}==orig
maxmark=max(uniform[k]*marks[k] for k in names); cap={k:min(orig[k][0],int(maxmark/marks[k])) for k in names}
assert len(a['names'])==63 and budget==D(a['marked_budget_usd'])==D('435.59')
assert all((r['maximum_lots'],r['native_lots'],D(r['signal_mark_usd']),D(r['limit_usd']))==(cap[k],orig[k][0],marks[k],limits[k]) for k,r in zip(names,a['names']))
fit=a['growth_floor_optimization']; assert fit['lot_caps']==cap
subset={'uniform':uniform,'growth_floor':dict(zip(names,fit['lots']))}
assert [r['lots'] for r in fit['rounding']['candidates'] if r['mix_fraction']==fit['rounding']['selected_mix_fraction'] and r['feasible']]==[fit['lots']]
risk=inputs['risk_profile']; config=read(archive/'research/studies/path_allocation/protocol.json')
results={}
for arm,book in data['books'].items():
 q=subset[arm]; rec=a['packages'][arm]
 assert len(q)==63 and all(type(n)is int and 0<=n<=cap[k] for k,n in q.items())
 first_orders={k:(D(n),limits[k]) for k,n in q.items() if n}
 reserve=sum(n*p*(1+fee) for n,p in first_orders.values()); assert reserve==D(rec['reserved_usd'])<=initial
 assert sum(q[k]*marks[k] for k in q)==D(rec['marked_usd'])==budget
 assert D(rec['signal_share_of_nav'])==budget/initial
 assert set(rec['design_states'])==set(rec['independent_states'])=={'all_fills','no_buys','no_sales','no_fills'}
 for split in ('design_states','independent_states'):
    for k,v in rec[split].items():
     assert v['expected_shortfall']<=risk['annual_loss_limit'] and v['tail_drawdown_constraint_value']<=risk['drawdown_limit'] and v['annualized_volatility']<=risk['annual_volatility_limit'] and v['largest_weight']<=config['max_name_fraction'] and v['risky_weight']<=config['max_equity_fraction']
     if split=='independent_states':assert v['var_upper_95']<=risk['annual_loss_limit']
 positions=Counter(); cash=initial; receivables=[]; claim_rows=[]; market_cost=D(0); fees=D(0); gross_released=D(0); claim_release_count=0; orders_by_signal={}; exec_rows={}; fills=[]; waiting={}; peak=initial; max_dd=D(0); prior_positions={}; path_logs=[]; margin=initial
 for day,row in zip(days,book['daily'],strict=True):
    assert day.isoformat()==row['date']; before=dict(positions)
    for sym,event in events.get(day,{}).items():
     if sym not in positions:continue
     assert event.split_ratio==1 and not event.basis_failure and not event.cash_failure
     if event.cash_usd:
      amount=positions[sym]*D(str(event.cash_usd)); due=event.payable_on.date()
      assert event.event_type=='dividends'
      receivables.append((due,amount))
      claim_rows.append((day,sym,positions[sym],D(str(event.cash_usd)),due))
    due_now=[v for d,v in receivables if d==day]; cash+=sum(due_now); gross_released+=sum(due_now); claim_release_count+=len(due_now)
    receivables=[(d,v) for d,v in receivables if d>day]
    if day in waiting:
      signal,orders=waiting[day]
      got=book['execution'][str(signal)]; assert got['scheduled_close']==str(day)
      actual={r['security_id']:r for r in got['orders']}; assert set(actual)==set(orders) and len(actual)==len(got['orders'])
      statuses=Counter(); successes=0
      for sym,(n,lim) in sorted(orders.items()):
       assert n>0
       px=quote_raw(day,sym); r=actual[sym]; assert px==D(r['modeled_close_usd']) and n==D(r['lots']) and lim==D(r['limit_usd'])
       assert (day,sym) not in halts and (day,sym) in traded and r['native_trade_access'] and not r['source_halt']
       margin=min(margin,abs(lim-px))
       if px>lim:status='outside_presubmitted_limit'; assert r['fee_usd'] is None
       else:
        status='filled'; spend=n*px; commission=spend*fee; assert commission==D(r['fee_usd']) and spend+commission<=cash
        cash-=spend+commission; fees+=commission; market_cost+=spend; positions[sym]+=n; successes+=1
        fills.append((str(day),sym,n,px,commission))
       assert status==r['status']; statuses[status]+=1
      assert dict(statuses)==got['status_counts']; exec_rows[signal]=(len(orders),successes)
    receivable=sum((v for _,v in receivables),D(0)); marked=sum((n*quote_raw(day,sym) for sym,n in positions.items()),D(0))
    nav=cash+receivable+marked; peak=max(peak,nav); dd=1-nav/peak;max_dd=max(max_dd,dd)
    assert (nav,cash,receivable,marked,D(0))==tuple(D(row[k]) for k in ('nav_usd','settled_cash_usd','dividend_receivables_usd','marked_positions_usd','unsettled_sales_usd'))
    assert (len(positions),len(receivables))==(row['position_count'],row['receivable_count']); assert abs(dd-D(row['drawdown']))<D('1e-38')
    if str(day) in book['checkpoints']:assert {k:D(x) for k,x in book['checkpoints'][str(day)]['positions'].items()}==dict(positions)
    if day in pair:
     audit=book['decisions'][str(day)]; assert {k:D(n) for k,n in audit['signal_positions'].items()}==dict(positions) and D(audit['signal_nav_usd'])==nav and D(audit['settled_cash_on_signal_usd'])==cash
     if day==first:orders=first_orders
     else:
      targets={k:D(v) for k,v in audit['native_target_weights'].items()};assert len(targets)==334 and len(set(targets.values()))==1 and sum(targets.values())<=maxfrac
      orders={}
      as_of={k:sigprice(day,k) for k in targets.keys()|positions.keys()}
      assert all(as_of[k]==D(v) for k,v in audit['signal_marks_usd'].items())
      for k,px in as_of.items():
       n=int(nav*targets.get(k,0)/px)-positions.get(k,0)
       if n:
        assert n>0; orders[k]=(D(n),(px*D('1.05')).quantize(D('.01'),rounding=ROUND_FLOOR))
      assert sum(n*lim*(1+fee) for n,lim in orders.values())<=cash
     waiting[pair[day]]=(day,orders);orders_by_signal[day]=orders;prior_positions[day]=dict(positions)
    path_logs.append((row['date'],str(cash),str(receivable),str(marked),str(nav)))
 assert claim_rows==[(dt(r['date']),r['security_id'],D(r['opening_lots']),D(r['cash_per_share_usd']),dt(r['payable_on'])) for r in book['dated_rights']]
 assert sorted(fills)==sorted((d,s,D(q),D(p),D(f)) for d,s,q,p,f in book['fills'])
 assert book['sale_proceeds_by_release']=={} and book['accounting']['released_dividend_claims']==claim_release_count
 assert (gross_released,nav,market_cost,fees)==tuple(D(book['accounting'][k]) for k in ('gross_distributions_usd','terminal_nav_usd','traded_notional_usd','fees_usd'))
 assert nav==D('100030.451159' if arm=='uniform' else '100024.591910')
 assert abs(max_dd-D(book['accounting']['maximum_drawdown']))<D('1e-38')
 assert list(exec_rows.values())==([(18,17),(57,56)] if arm=='uniform' else [(16,15),(53,52)])
 print(arm,'opening,submission and fill quantities',exec_rows,'terminal cash/claims/marked/NAV',cash,receivable,marked,nav,'total fees',fees,'cash rights paid',gross_released,'pending',receivables,'all calendar NAV identities exact',flush=True)
 results[arm]=(dict(positions),nav,cash,receivable,prior_positions[second],orders_by_signal[second],path_logs)
 assert len(book['fills'])==(73 if arm=='uniform' else 67)
left,right=results['uniform'],results['growth_floor']
assert left[0]==right[0] and len(left[0])==61 and left[4]!=right[4] and left[5]!=right[5]
assert left[1]-right[1]==left[2]-right[2]+left[3]-right[3]
print('identical final positions',len(left[0]),'uniform minus candidate final NAV/cash/rights',left[1]-right[1],left[2]-right[2],left[3]-right[3],flush=True)
print('risk profiles checked on fixed four masks, no sale settlements, no stock splits',sha(stage/'result.json'))
