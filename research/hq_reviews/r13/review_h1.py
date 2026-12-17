"""Independent S05-H1 check for 5bf82b8f. BASE=f434111, separate directory with s05_inputs.json.
Usage: python -I -B review_h1.py BASE PATH_TO_MANIFEST. Requires PyArrow.
"""
import io
import json
import sys
import math
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha1, sha256
from pathlib import Path
import pyarrow.parquet as pq

if not __debug__:
    raise RuntimeError("run without -O")

A, B = 'M04', '2021'
H, ML = 'history', 'boosted_market'
LEVELS = (F(1,20), F(1,2), F(19,20))
OK, GAP, CENS = 'complete_conditional_holder_path', 'holder_event_incomplete', 'censored_at_development_end'
YEAR = '2021-08-31'

def avg(xs):
    return sum(xs,F(0)) / len(xs)

def show(q):
    with localcontext() as c:
        c.prec = 46
        return format(D(q.numerator) / q.denominator, '.12f')

def pins(base, manifest):
    m = manifest.read_bytes()
    assert sha256(m).hexdigest() == '09de5e5b4501426e686d86ff3bfdc35be35977edfe4266943d1ac7c4aa213934'
    a = json.loads(m)
    raws = []
    for p in a['inputs']:
        x = (base/p['path']).read_bytes()
        assert sha256(x).hexdigest() == p['sha256']
        assert sha1(b'blob %d\0'%len(x)+x).hexdigest() == p['blob']
        raws.append(x)
    assert len(raws) == 13
    return raws, a['status_sha256']

def forecasts(raws):
    j = lambda i: json.loads(raws[i], parse_float=F)
    out = {}
    support = j(11)['forecast_support']
    for group,i in ((A,0),(B,1)):
        f = j(i)['signals']
        ranks = j(8+i)['signals']
        if group == B:
            new = j(10)['signals']
            assert list(new) == [YEAR] and ranks[YEAR]['matched'] == 16
            assert set(ranks[YEAR]['ids']) - set(new[YEAR]['ids']) == {'CUSIP.68902V107'}
            assert set(new[YEAR]['ids']) - set(ranks[YEAR]['ids']) == {'CUSIP.760759100'}
            ranks.update(new)
        assert f.keys() == ranks.keys() == support[group].keys() and len(f) == 12
        for day,r in f.items():
            ds = ranks[day]
            assert ds['ids'] == r['ids'] and len(set(r['ids'])) == len(r['ids']) == 16
            assert r['training_dates'][0] < r['training_dates'][1] < r['last_train_exit'] < day
            assert len(ds['ranks']) == ds['matched'] == len(ds['complete_intervals']) == 60
            assert all(i[0] < i[1] < i[2] < day for i in ds['complete_intervals'])
            assert all(len(rr) == 16 for rr in ds['ranks'])
            assert support[group][day] == {'assets':16,'scenarios':60}
            for k,issue in enumerate(r['ids']):
                key = day,issue
                assert key not in out
                pair = [r['forecasts'][m][k] for m in (H, ML)]
                assert all(len(row)==3 and -1 <= row[0] <= row[1] <= row[2] for row in pair)
                out[key] = (group,*pair)
    assert len(out) == 384
    return out

def selected(raws,keys,stamp):
    source = pq.ParquetFile(io.BytesIO(raws[2]))
    meta = source.read(columns=['signal_date','security_id','entry','end','next_scheduled_session',
                                'outcome_status','historical_first_version_confirmed','unpriced_days','blocked_events'])
    pos = {}
    states = {}
    identity = lambda a:(str(a['signal_date'])[:10], a['security_id'])
    for n,r in enumerate(meta.to_pylist()):
        k = identity(r)
        if k not in keys:
            continue
        assert k not in pos and r['historical_first_version_confirmed'] is False
        pos[k] = n
        states[k] = r['outcome_status']
        if k[0] == '2021-11-30':
            assert states[k] == CENS
            continue
        assert r['next_scheduled_session'] == r['entry']
        assert k[0] < str(r['entry'])[:10] < str(r['end'])[:10] <= '2021-12-31'
        assert states[k] in (OK,GAP) and r['unpriced_days'] == 0
        assert r['blocked_events'] == int(states[k]==GAP)
    assert pos.keys() == keys.keys()
    payload = ''.join(','.join((*k,states[k]))+'\n' for k in sorted(pos)).encode()
    assert sha256(payload).hexdigest() == stamp
    assert Counter(states.values()) == {OK:360,GAP:8,CENS:16}
    event = pq.ParquetFile(io.BytesIO(raws[3])).read(columns=['signal_date','security_id','date',
                                 'event_type','event_status','cash_failure','basis_failure'])
    failures = [r for r in event.to_pylist() if states.get(identity(r)) == GAP]
    assert len(failures) == len(set(map(identity,failures))) == 8
    for r in failures:
        assert r['cash_failure'] and not r['basis_failure']
        assert r['event_status'] == 'unresolved_cash_amount_or_payment' and r['event_type']=='dividends'
    print('sha384', stamp, '360 complete, 8 missing events, 16 censored')
    complete = sorted(k for k in states if states[k] == OK)
    table = source.read(columns=['signal_date','security_id','entry_close_usd','units_at_exit','exit_close_usd',
                                 'cash_per_entry_unit','gross_holder_return_before_costs']).take([pos[k] for k in complete])
    err = F(0)
    y = {}
    for k,r in zip(complete,table.to_pylist(), strict=True):
        assert identity(r) == k and r['entry_close_usd'] > 0
        amount = lambda f: F.from_float(r[f])
        y[k] = amount('gross_holder_return_before_costs')
        alt = (amount('units_at_exit')*amount('exit_close_usd')+amount('cash_per_entry_unit'))/amount('entry_close_usd')-1
        err = max(err,abs(y[k]-alt))
    assert err <= F('1e-12') and len(y)==360
    print('max absolute error on binary inputs',float(err),err)
    print('label digest (signal_date,security_id,float.hex LF)',
          sha256(''.join(f'{d},{k},{float(y[d,k]).hex()}\n' for d,k in complete).encode()).hexdigest())
    return y, states

def loss(y,x,t):
    return t*(y-x) if y>=x else (1-t)*(x-y)

def dates(keys,y,states):
    values = defaultdict(list)
    for k in sorted(keys):
        if states[k] == CENS:
            continue
        d,_ = k
        group,h,b = keys[k]
        if states[k] == GAP:
            lo,hi = sorted([10000*(b[0]-h[0])*v for v in (-LEVELS[0],1-LEVELS[0])])
            direct = [10000*(loss(z,b[0],LEVELS[0])-loss(z,h[0],LEVELS[0])) for z in (-1,max(b[0],h[0]))]
            assert [lo,hi] == sorted(direct)
            values[group,d].append((None,lo,hi))
            continue
        ys = y[k]
        metrics = tuple(v for pred in (h,b) for t,x in zip(LEVELS,pred) for v in (10000*loss(ys,x,t),F(ys<=x)))
        delta = metrics[6]-metrics[0]
        values[group,d].append((metrics,delta,delta))
    daily = {A:[],B:[]}
    for (group,d),rows in sorted(values.items()):
        matched = [a for a,_,_ in rows if a is not None]
        assert len(rows)==16 and 14<=len(matched)<=16
        means = [avg(col) for col in zip(*matched)]
        daily[group].append((d,len(matched),means[6]-means[0],avg([r[1] for r in rows]),
                             avg([r[2] for r in rows]),means))
    assert [len(daily[g]) for g in (A,B)] == [12,11]
    assert [sum(x[1] for x in daily[g]) for g in (A,B)] == [189,171]
    return daily

def resampled(nums):
    # Convolution of three length-3 circular block sums and the last 2/3.
    n=len(nums)
    parts=Counter({0:1})
    for length in (3,3,3,n-9):
        segment=Counter(sum((nums+nums)[p:p+length]) for p in range(n))
        step=Counter()
        for v,a in parts.items():
            for z,b in segment.items():
                step[v+z]+=a*b
        parts=step
    assert sum(parts.values())==n**4
    assert sum(z*c for z,c in parts.items()) == sum(nums)*n**4
    return sorted(parts.items())

def quantile(left,right=None):
    if right is None:
        right=[(0,1)]
    n=sum(v for _,v in left)*sum(v for _,v in right)
    def count(cap):
        i=len(right)-1
        mass=sum(v for _,v in right)
        ans=0
        for value,c in left:
            while i>=0 and value+right[i][0]>cap:
                mass-=right[i][1]
                i-=1
            if i<0:
                break
            ans+=mass*c
        return ans
    def at(m):
        k=(n*m+39)//40
        start=left[0][0]+right[0][0]-1
        end=left[-1][0]+right[-1][0]
        while start+1<end:
            mid=(start+end)//2
            if count(mid)>=k:
                end=mid
            else:
                start=mid
        assert count(end-1)<k<=count(end)
        return end,k,count(end-1),count(end)
    return n,at(1),at(39)

def report(daily):
    unit=math.lcm(*(r[2].denominator for rows in daily.values() for r in rows))
    law={g:resampled([int(r[2]*unit) for r in rows]) for g,rows in daily.items()}
    for label,groups in (('all',(A,B)),('2020',(A,)),('2021',(B,))):
        rows=[r for g in groups for r in daily[g]]
        n=len(rows)
        delta,low,high=[avg([r[i] for r in rows]) for i in (2,3,4)]
        size,l,r=quantile(*(law[g] for g in groups))
        print(label,n,'dates',sum(r[1] for r in rows),'bp',show(delta),'exact',delta)
        print('bootstrap',size,show(F(l[0],unit*n)), show(F(r[0],unit*n)), 'ranks/counts',l[1:],r[1:])
        print('missing bounds bp',show(low),show(high),'exact',low,high)
        metrics=[avg(t) for t in zip(*(row[5] for row in rows))]
        for i,m in enumerate((H,ML)):
            print(m,'loss.bp/cdf',*[show(x) for x in metrics[i*6:i*6+6]])
        changes=[]
        for g in groups:
            block=daily[g]
            for i in range(len(block)-2):
                v=(n*delta-sum(z[2] for z in block[i:i+3]))/(n-3)
                changes.append((v,block[i][0],block[i+2][0]))
        print('delete3',len(changes),'min',show(min(changes)[0]),min(changes)[1:],'max',
              show(max(changes)[0]),max(changes)[1:],'flips',sum(x[0]*delta<0 for x in changes))

def main():
    raw, target = pins(Path(sys.argv[1]),Path(sys.argv[2]))
    keys = forecasts(raw)
    y,states = selected(raw,keys,target)
    report(dates(keys,y,states))

if __name__ == '__main__':
    main()
