"""Independent audit of M2's saved, stopped identity. No optimizer or engine."""
import argparse
from collections import defaultdict
from decimal import Decimal as D
from fractions import Fraction as Q
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack


def check(ok, text):
    if not ok:
        raise ValueError(text)


def read(path, pin=None):
    raw=path.read_bytes()
    check(pin is None or sha256(raw).hexdigest()==pin, str(path))
    return json.loads(raw)


def as_array(vector):
    return '<f8', (len(vector),), pack('<%dd'%len(vector),*vector)


def call_receipts(book,tape,steps):
    # Reconstruct the binary call receipts directly from dated quantities and the frozen
    # law, including liquidation-only columns with the worst same-row stock return.
    closes={(t,k):Q(str(p)) for t,k,p,_ in tape['marks'] if p is not None}
    before=[e for e in steps if e['step']=='solve_before']
    after=[e for e in steps if e['step']=='solve_after']
    check(len(before)==len(after)==len(book['signals'])==12,'12 decisions')
    for number,(start,stop,(t,s)) in enumerate(zip(before,after,book['signals'].items(),strict=True),1):
        check(start['number']==stop['number']==number and start['day']==t,'order')
        names,prob,rows=tape['study'][t]
        extra=sorted(set(s['positions'])-set(names))
        universe=names+extra
        current=[float(Q(s['positions'][k])*closes[t,k]/Q(s['nav_usd'])) if k in s['positions'] else 0
                 for k in universe]
        matrix=[item for row in rows for item in row+[min(row)]*len(extra)]
        values=('<f8',(len(rows),len(universe)),as_array(matrix)[2])
        args=('markowitz',values,as_array(prob),as_array([.1]*len(names)+[0.]*len(extra)),as_array(current),
              3.0,.0003,.8)
        check(sha256(repr(args).encode()).hexdigest()==start['argument_sha256'],'solver input '+t)
        solution=[float(s['targets'][k]) for k in universe]
        check(sha256(json.dumps(solution).encode()).hexdigest()==stop['weights_sha256'],'solver output '+t)
        check(stop['success'] and stop['gap']<=1e-7,'optimality receipt '+t)
    return dict(checked_input_sha256=len(before), checked_output_sha256=len(after),
                maximum_reported_gap=max(e['gap'] for e in after))


def by_date(book,field):
    if field=='signals':
        return book[field]
    result=defaultdict(list)
    for row in book[field]:
        t=row['date'] if field=='daily' else row[0]
        if t<='2020-12-30':
            result[t].append(row)
    return result


def compare(a,b,expected,tape):
    check(expected['orientation']=='observed minus archived' and expected['through']=='2020-12-30','orientation')
    dates={}
    for field in ('signals','submitted','fills','daily'):
        x,y=by_date(a,field),by_date(b,field)
        changes=sorted(t for t in (set(x)|set(y)) if x.get(t)!=y.get(t))
        dates[field]={'dates_changed':len(changes),'first':changes[0]}
    check(dates==expected['changes'],'changed dates')
    t=dates['submitted']['first']
    when=dates['fills']['first']
    check(t=='2020-01-31' and when==dates['daily']['first']=='2020-02-03','first cash effect')
    check(dates['signals']['first']=='2019-12-31','first decision')
    for signal in ('2019-12-31',t):
        sides=[obj['signals'][signal] for obj in [a,b]]
        states=[{k:v for k,v in x.items() if k not in ('targets','full_local_orders')} for x in sides]
        check(states[0]==states[1],'common money state')
        l,r=[x['targets'] for x in sides]
        check(l.keys()==r.keys(),'common target support')
        gap=max(abs(Q(l[k])-Q(r[k])) for k in l)
        check(gap==Q(expected['max_weight_distance'][signal]),'weight distance')
    base=Q(states[0]['nav_usd'])
    check(base==Q(expected['common_NAV_USD']),'common NAV')
    closes={(d,k):Q(str(p)) for d,k,p,_ in tape['marks'] if d in (t,when) and p is not None}
    signal_px={k:Q(str(p)) for _,k,_,_,p in tape['signals'][t] if p is not None}
    lots=[]
    for obj in (a,b):
        order=by_date(obj,'submitted')[t][0][2]
        lots.append({k:Q(n) for k,n,p in order})
    old,new=lots
    changed={k for k in set(old)|set(new) if old.get(k,0)!=new.get(k,0)}
    records=expected['integer_boundaries']
    check({r['security_id'] for r in records}==changed and len(records)==len(changed)==3,'boundary set')
    sale_delta=Q()
    for rec in records:
        k=rec['security_id']
        n=Q(states[0]['positions'][k])
        price=closes[t,k]
        check(price==signal_px[k] and n==Q(rec['prior_units']), k+' reference')
        for s,batch,side in zip(sides,lots,['archived','observed'],strict=True):
            # Work in units. An exact quotient determines the integer target.
            units=base*Q(s['targets'][k])/price
            displacement=units-n
            change=units//1-n
            check(displacement*price==Q(rec[side]['distance_USD']),k+' threshold')
            check(-1<displacement<1 and change==batch.get(k,0)==rec[side]['order_shares'],k+' floor')
        sale_delta+=(old.get(k,0)-new.get(k,0))*closes[when,k]
    cash_change={}
    for date,section in [(when,'first_money_delta'),('2020-12-30','terminal_delta')]:
        left,right=[by_date(obj,'daily')[date][0] for obj in (a,b)]
        claim={k:Q(right[k])-Q(left[k]) for k in left if k.endswith('_usd')}
        check(claim=={k:Q(v) for k,v in expected[section].items()},section)
        check(sum(claim.values())==2*claim['nav_usd'],'bridge '+date)
        cash_change[date]=claim['nav_usd']
    commissions=[]
    for obj,side in zip((a,b),('archived','observed'),strict=True):
        fills=by_date(obj,'fills')
        commissions.append(sum(Q(row[4]) for row in fills[when]))
        daily=by_date(obj,'daily')
        submitted=by_date(obj,'submitted')
        observed=dict(drawdown=max(Q(v[0]['drawdown']) for v in daily.values()),
                      fees_USD=sum(Q(row[4]) for group in fills.values() for row in group),
                      fills=sum(map(len,fills.values())),nav_USD=Q(daily['2020-12-30'][0]['nav_usd']),
                      notional_USD=sum(abs(Q(row[2]))*Q(row[3]) for group in fills.values() for row in group),
                      submitted=sum(len(v[0][2]) for v in submitted.values()))
        check(observed=={k:Q(v) for k,v in expected[side].items()},side+' totals')
    delta=commissions[1]-commissions[0]
    check(delta==sale_delta*Q(3,10000)==Q(expected['fee_delta_first_day_USD'])==-cash_change[when],
          'first commission explains first NAV divergence')
    return dict(first_changes=dates,changed_lots=len(changed),net_extra_sales_usd=money(sale_delta),
                fee_delta_usd=money(delta),first_nav_delta_usd=money(cash_change[when]),
                terminal_nav_delta_usd=money(cash_change['2020-12-30']))


def money(q):
    return str(D(q.numerator)/D(q.denominator))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ['base','work','source','out']:
        parser.add_argument('--'+key,type=Path,required=True)
    arg=parser.parse_args()
    folder=arg.work/'run'
    frozen=read(arg.source/'inputs.json','60d1fee6e02a8c4cc2ae22fca0f41eaf40337d1b52271b4d456b25a6cecea99c')
    report=read(arg.source/'result.json','a0acb7e2bdf710bf808b55d1281eb8b0cb6fa2490db2880d958ad0715969e551')
    summary=report['status']
    check(summary==read(folder/'status.json'),'status')
    check(summary['approved_sha']=='dc136544d44b88897f11751bcc845ebc3eb58c0f','approved SHA')
    check(summary['status']=='UNKNOWN' and summary['attempts']==['identity'] and not summary['accepted']
          and summary['unknown_mass']=='1' and summary['reason']=='identity signals,submitted,fills,daily',
          'irreversible stop')
    check(not any(p.name.startswith(('prefix','full')) for p in folder.iterdir()),'zero downstream books')
    check((folder/'active').read_text()=='sealed','seal')
    steps=[json.loads(line) for line in (folder/'steps.jsonl').read_text().splitlines()]
    check(steps[-1]['status']=='stop' and steps[-1]['reason']==summary['reason'],'journal termination')
    key='research/mop_dynamic_policy/nominal_backtest/result.json'
    nominal=read(arg.base/key,frozen['base'][key])['branches']['markowitz_standard']
    live=read(folder/'identity.json',report['files']['identity.json'])
    raw=gzip.decompress((arg.work/'identity.json.gz').read_bytes())
    check(sha256(raw).hexdigest()==frozen['cases']['identity']['sha256'],'frozen neutral payload')
    tape=json.loads(raw)
    boundary=read(arg.source/'boundary.json')
    result={'comparison':compare(nominal,live,boundary,tape),'calls':call_receipts(live,tape,steps),
            'status':summary['status'],'reason':summary['reason'],'unknown_mass':summary['unknown_mass'],
            'new_optimizations':0}
    arg.out.write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps(result))


if __name__=='__main__':
    main()
