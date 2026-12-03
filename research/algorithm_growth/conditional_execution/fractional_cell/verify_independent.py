from fractions import Fraction as F
from pathlib import Path
import json
import sys
import hashlib

root = Path(sys.argv[1])
protocol, recorded = (json.loads((root / name).read_bytes()) for name in ('protocol.json','result.json'))
scenarios = {row['name']: row for row in protocol['scenarios']}
assert sum([F(row['weight']) for row in scenarios.values()]) == 1
assert set(scenarios) == {'A','B','flat'} and [F(scenarios[s]['weight'])*500 for s in ('A','B','flat')] == [3,3,494]
hold, order = protocol['initial_holding'], protocol['buy_order']
x0,y0 = F(hold['signal_price_usd']),F(order['signal_price_usd'])
initial_cash, size, nx = F(protocol['cash_usd']), order['shares'], hold['shares']
limit, fee = F(order['limit_price_usd']), F(order['commission_rate'])
assert (initial_cash,nx,x0,size,y0,limit,fee)==(8000,10,200,2,500,500,F(3,10_000))

def ledger(f):
    qty = f * size
    cash = initial_cash - qty * limit * (1+fee)
    start = cash + nx * x0 + qty * y0
    assert cash >= 0 and start > 0
    money = {s: cash + nx*F(r['holding_price_usd']) + qty*F(r['buy_price_usd']) for s,r in scenarios.items()}
    losses = {s: 1 - amount/start for s,amount in money.items()}
    wloss = [losses[s] for s in scenarios for _ in range(int(F(scenarios[s]['weight'])*500))]
    assert len(wloss)==500
    var = sorted(wloss)[494]
    above = {s for s,v in losses.items() if v>F(1,10)}
    at = {s for s,v in losses.items() if v==F(1,10)}
    return cash,start,losses,F(sum(v>F(1,10) for v in wloss),500),var,above,at

l,r=F(10000,30003),F(20000,29997)
flist = [F(i,2) for i in range(3)] + [l,r] + [(0+l)/2,(l+r)/2,(r+1)/2]
records = sum((recorded[group] for group in ('whole_share_executions','strict_threshold_boundaries','open_interval_checks')),[])
assert [F(row['fraction']) for row in records] == flist
for f,row in zip(flist,records):
    cash,nav,losses,p,v,above,at=ledger(f)
    assert (cash,nav,p,v)==tuple(F(row[k]) for k in ('cash_usd','marked_nav_usd','probability','var'))
    assert {s:F(a) for s,a in row['losses'].items()}==losses and set(row['at_threshold'])==at and set(row['above'])==above
    assert F(row['executed_shares'])==f*size
    assert p==(F(3,250) if l<f<r else F(3,500))
    assert v==min(losses['A'],losses['B'])

def scalar(rowvals):
    return {k:F(v) for k,v in rowvals.items()}

assert scalar({k:recorded[k] for k in ('initial_nav_usd','full_debit_usd','full_commission_usd','full_transition_cost_usd')})==dict(initial_nav_usd=10000,full_debit_usd=F(10003,10),full_commission_usd=F(3,10),full_transition_cost_usd=F(3,10))
xs=[ledger(F(i,2)) for i in range(3)]
assert [x[4] for x in xs]==[F(9,100),F(3000,28571),F(9000,99997)]
assert [scalar(recorded['maxima'][key]) for key in ('binary','whole_shares','continuous')] == [
    {'probability':x[3],'var':x[4]} for x in (xs[2],xs[1],xs[1])]
for s in ('A','B','flat'):
    endpoint = [x[1]*(x[2][s] - F(1,10)) for x in (xs[0],xs[2])]
    slope=endpoint[1]-endpoint[0]
    assert list(map(F,recorded['threshold_lines'][s])) == [endpoint[0],slope]
    zero=-endpoint[0]/slope
    assert (str(zero) if 0 < zero < 1 else None)==recorded['threshold_breakpoints'][s]
assert list(map(F,recorded['var_candidate_fractions']))==[F(0),F(1,2),F(1)]
print("PASS",len(records),"records; 500 equally weighted states, order statistic 495; boundaries",l,r)
print("result sha256:",hashlib.sha256((root/'result.json').read_bytes()).hexdigest())
