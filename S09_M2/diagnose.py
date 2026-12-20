"""Ex-post zero-control diagnosis using two saved M books, without a solver."""
from decimal import Decimal as D, getcontext
from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import common as c
from common import need, read, RUN, BASE, HERE

getcontext().prec=60
PIN=HERE/'boundary.json'


def compare():
    lock=read(c.LOCK)
    book=read(HERE/'result.json')
    status=book['status']
    need(status['attempts']==['identity'] and status['status']=='UNKNOWN','scope')
    key=c.MOP+'nominal_backtest/result.json'
    need(c.file_sha(BASE/key)==lock['base'][key],'nominal')
    a=c.cut(read(BASE/key)['branches'][c.BRANCH],c.END)
    need(c.receipt(a)==lock['controls'][c.BRANCH],'archived M')
    need(c.file_sha(RUN/'identity.json')==book['files']['identity.json'],'saved M')
    b=read(RUN/'identity.json')
    need(c.receipt(b)==book['identity']['ledger_sha256'],'ledger')
    need(list(a['signals'])==list(b['signals']) and
         [r['date'] for r in a['daily']]==[r['date'] for r in b['daily']]==lock['calendar'],'calendar')
    early=c.EARLY[1]
    day=c.EXEC[1]
    out={}
    for k in ('signals','submitted','fills','daily'):
        def per_day(z):
            if k=='signals':
                return z[k]
            result={}
            for row in z[k]:
                result.setdefault(row['date'] if k=='daily' else row[0],[]).append(row)
            return result
        x,y=per_day(a),per_day(b)
        changed=[d for d in sorted(x.keys()|y.keys()) if x.get(d)!=y.get(d)]
        out[k]=dict(dates_changed=len(changed),first=changed[0])
    need([v['first'] for v in out.values()]==[c.ORIGIN,early,day,day],'first changes')
    # No counterfactual path. Price, NAV and held amounts are those of the common
    # state immediately before the first differing batch. All arithmetic is decimal.
    drift={}
    for t in c.EARLY:
        left,right=[z['signals'][t] for z in (a,b)]
        for field in left.keys()-{'full_local_orders','targets'}:
            need(left[field]==right[field],field)
        la,lb=left['targets'],right['targets']
        need(la.keys()==lb.keys(),'target support')
        drift[t]=max(abs(D(la[k])-D(lb[k])) for k in la)
    audit={r['date']:r for r in b['audit']}
    nav=D(left['nav_usd'])
    lines=[]
    deltas=[]
    for z in (a,b):
        batch,=[row[2] for row in z['submitted'] if row[0]==early]
        lines.append({k:(D(n),D(lim)) for k,n,lim in batch})
        deltas.append({k:(D(n),D(price),D(fee)) for t,k,n,price,fee in z['fills'] if t==day})
    def changed(rows):
        x,y=rows
        return sorted(k for k in x.keys()|y.keys() if x.get(k)!=y.get(k))
    diff=changed(lines)
    need(diff==changed(deltas),'unmatched executions')
    bounds=[]
    for k in diff:
        held=D(left['positions'][k])
        price=D(audit[early]['marks'][k])
        need(price==D(audit[early]['references'][k]),'mark vs reference')
        values=[]
        for i,targets in enumerate((la,lb)):
            gap=nav*D(targets[k])-price*held
            delta=D(int(nav*D(targets[k])/price))-held
            need(abs(gap)<price and delta==lines[i].get(k,(0,))[0]==deltas[i].get(k,(0,))[0],'floor')
            values.append(dict(distance_USD=gap,order_shares=int(delta)))
        need(values[0]['distance_USD']*values[1]['distance_USD']<0,'boundary')
        bounds.append(dict(security_id=k,prior_units=held,archived=values[0],observed=values[1]))
    def totals(z):
        return dict(nav_USD=D(z['daily'][-1]['nav_usd']),
                    submitted=sum(len(row[2]) for row in z['submitted']),fills=len(z['fills']),
                    fees_USD=sum(D(row[4]) for row in z['fills']),
                    notional_USD=sum(abs(D(row[2]))*D(row[3]) for row in z['fills']),
                    drawdown=max(D(row['drawdown']) for row in z['daily']))
    def delta(d):
        x,y=[next(row for row in z['daily'] if row['date']==d) for z in (a,b)]
        v={k:D(y[k])-D(x[k]) for k in x if k.endswith('_usd') and k!='nav_usd'}
        need(sum(v.values())==D(y['nav_usd'])-D(x['nav_usd']),'NAV bridge')
        return dict(v,nav_usd=sum(v.values()))
    fees=[sum(v[2] for v in rows.values()) for rows in deltas]
    change=delta(day)
    need(change['nav_usd']==fees[0]-fees[1],'first change from fees')
    return dict(orientation='observed minus archived',through=c.END,changes=out,
                max_weight_distance=drift,common_NAV_USD=nav,integer_boundaries=bounds,
                fee_delta_first_day_USD=fees[1]-fees[0],first_money_delta=change,
                archived=totals(a),observed=totals(b),terminal_delta=delta(c.END))


if __name__=='__main__':
    data=compare()
    blob=(json.dumps(data,ensure_ascii=False,sort_keys=True,default=str,indent=2)+'\n').encode()
    if sys.argv[1:]==['save']:
        with PIN.open('xb') as f:
            f.write(blob)
    else:
        need(sys.argv[1:]==['check'] and PIN.read_bytes()==blob,'diagnostic')
    print(blob.decode())
