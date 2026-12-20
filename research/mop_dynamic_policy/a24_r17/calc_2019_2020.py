#!/usr/bin/env python3
"""R17 A24: точные поключевые границы, только разрешенный CSV"""
import argparse
import csv
import hashlib
import io
from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DIR = Path(__file__).resolve().parent
SOURCE = ROOT / 'research/hq_reviews/r17/volume_2019_2020.csv'
SHA = '5be0ca584a0cbff31e8b4d327580b7685a65ca5194502155cba59bd4d5a5f7f0'
SERIES = 'ABCD'
SIDES = ('buy', 'sell', 'both')


def validate_calendar(rows):
    signals = defaultdict(dict)
    for r in rows:
        lag = date.fromisoformat(r['lag'])
        signal = date.fromisoformat(r['signal'])
        execution = date.fromisoformat(r['execution'])
        assert lag < signal < execution, (r['year'], lag, signal, execution)
        assert execution.year == int(r['year']), (r['year'], execution)
        pairs = signals[r['year']].setdefault(signal, set())
        pairs.add((lag, execution))
        assert len(pairs) == 1, (r['year'], signal, pairs)
    assert set(signals) == {'2019', '2020'}, set(signals)
    for year, by_signal in signals.items():
        assert len(by_signal) == 12, (year, len(by_signal))


def calendar_selftest():
    rows = []
    for year in (2019, 2020):
        for month in range(1, 13):
            signal = date(year, month, 15)
            rows.append(dict(year=str(year), signal=signal.isoformat(),
                             lag=(signal - timedelta(days=1)).isoformat(),
                             execution=(signal + timedelta(days=1)).isoformat()))
    validate_calendar(rows)
    bad_cases = []
    for field in ('lag', 'execution'):
        bad = [r.copy() for r in rows]
        bad[0][field] = bad[0]['signal']
        bad_cases.append(bad)
    bad = [r.copy() for r in rows]
    bad[0].update(lag='2018-12-29', signal='2018-12-30', execution='2018-12-31')
    bad_cases.append(bad)
    bad_cases.append([r.copy() for r in rows[1:]])
    bad = [r.copy() for r in rows]
    extra = bad[0].copy()
    extra['lag'] = '2019-01-13'
    bad.append(extra)
    bad_cases.append(bad)
    bad = [r.copy() for r in rows]
    extra = bad[0].copy()
    extra['execution'] = '2019-01-17'
    bad.append(extra)
    bad_cases.append(bad)
    bad = [r.copy() for r in rows]
    bad.append(dict(year='2019', lag='2019-01-19', signal='2019-01-20',
                    execution='2019-01-21'))
    bad_cases.append(bad)
    bad = [r.copy() for r in rows]
    bad[0]['signal'] = '2019-02-30'
    bad_cases.append(bad)
    bad_cases.append([r.copy() for r in rows if r['year'] == '2019'])
    for bad in bad_cases:
        try:
            validate_calendar(bad)
        except (AssertionError, ValueError):
            continue
        raise AssertionError('calendar violation was accepted')


def contribution(q, t, metric):
    n = max(0, abs(q) - t)
    return n if metric == 'volume' else int(n > 0)


def side_order(q, side):
    return q if side == 'both' or (side == 'buy' and q > 0) or (side == 'sell' and q < 0) else 0


def optimize(x, y, b, fixed, metric, independent, extreme):
    def candidates(q1, q2):
        if fixed is not None:
            return [fixed]
        a, c = abs(q1), abs(q2)
        return sorted({10000 * t // b for t in (0, a-1, a, c-1, c) if t >= 0})
    vals_x = candidates(x, 0 if independent else y)
    vals_y = candidates(y, 0) if independent else None
    options = []
    for vx in vals_x:
        for vy in (vals_y if independent else [vx]):
            cx = contribution(x, b * vx // 10000, metric)
            cy = contribution(y, b * vy // 10000, metric)
            options.append((cx - cy, vx, vy, cx, cy))
    return min(options, key=lambda z: (z[0] if extreme == 'min' else -z[0], z[1], z[2]))


def sign(lo, hi):
    if lo > 0: return 'positive'
    if hi < 0: return 'negative'
    if lo == hi == 0: return 'zero'
    if lo < 0 < hi: return 'crosses_zero'
    if lo == 0: return 'nonnegative_including_zero'
    return 'nonpositive_including_zero'


def selftest():
    calendar_selftest()
    for b in (1, 10):
        for x in range(-4, 5):
            for y in range(-4, 5):
                for side in SIDES:
                    a, c = side_order(x, side), side_order(y, side)
                    for metric in ('volume', 'count'):
                        for independent in (False, True):
                            for fixed in (None, 0, 10000 // b, 27000 // b):
                                vs = list(range(6)) if fixed is None else [b * fixed // 10000]
                                candidates = [(contribution(a, i, metric)-contribution(c, j, metric), i, j)
                                              for i in vs for j in (vs if independent else [i])]
                                for extreme in ('min','max'):
                                    z = optimize(a,c,b,fixed,metric,independent,extreme)
                                    target = (min if extreme == 'min' else max)(v[0] for v in candidates)
                                    assert z[0] == target, (x,y,side,b,metric,independent,fixed,extreme,z,target)
                                    if fixed is None:
                                        expected = min((i,j) for v,i,j in candidates if v == target)
                                        assert (b*z[1]//10000,b*z[2]//10000) == expected
    print('selftest: PASS')


def csv_bytes(fields, rows):
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--check', action='store_true')
    p.add_argument('--selftest', action='store_true')
    args = p.parse_args()
    selftest()
    if args.selftest and not args.check:
        return
    raw = SOURCE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    assert Counter(r['year'] for r in rows) == {'2019':584,'2020':597}
    validate_calendar(rows)
    groups = defaultdict(list)
    for r in rows:
        assert r['series'] in SERIES and int(r['signed_order']) != 0
        groups[r['year'],r['security_id'],r['lag']].append(r)
    keys = []
    for key, group in sorted(groups.items()):
        for col in ('signal','execution','lag_status','lag_volume'):
            assert len({r[col] for r in group}) == 1, (key,col)
        assert len({r['series'] for r in group}) == len(group), key
        r = group[0]
        q = int(r['lag_volume']) if r['lag_status'] == 'Q_conditional' else None
        assert (r['lag_volume'] != '') == (q is not None)
        assert q is None or q >= 0
        orders = {r['series']:int(r['signed_order']) for r in group}
        keys.append(dict(year=key[0],security_id=key[1],lag=key[2],signal=r['signal'],execution=r['execution'],status=r['lag_status'],conditional_volume='' if q is None else q,**{s:orders.get(s,'') for s in SERIES}))
    for yr,n,nq in (('2019',218,25),('2020',214,49)):
        k = [x for x in keys if x['year'] == yr]
        assert len(k)==n and sum(x['conditional_volume'] != '' for x in k)==nq
    bounds, witnesses = [], []
    for year in ('2019','2020'):
      year_keys = [k for k in keys if k['year']==year]
      for x,y in [(s,'') for s in SERIES] + list(combinations(SERIES,2)):
       for support in (('full',) if not y else ('full','common')):
        selected = [k for k in year_keys if (k[x] != '' or (y and k[y] != '')) and (support=='full' or (k[x] != '' and k[y] != ''))]
        for b in (1,10):
         for regime in ('conditional_Q','all_free'):
          for side in SIDES:
           for metric in ('volume','count'):
            totals = {}
            for model in (('shared',) if not y else ('shared','independent')):
             for extreme in ('min','max'):
              total = 0
              for k in selected:
               a=side_order(int(k[x]) if k[x] != '' else 0,side)
               c=side_order(int(k[y]) if y and k[y] != '' else 0,side)
               fixed = int(k['conditional_volume']) if regime == 'conditional_Q' and k['conditional_volume'] != '' else None
               z=optimize(a,c,b,fixed,metric,model=='independent',extreme)
               total += z[0]
               witnesses.append(dict(year=year,series_x=x,series_y=y,support=support,b=b,regime=regime,side=side,metric=metric,model=model,extreme=extreme,security_id=k['security_id'],lag=k['lag'],order_x=a,order_y=c,volume_source='conditional_Q' if fixed is not None else 'free',volume_x=z[1],volume_y=z[2],contribution_x=z[3],contribution_y=z[4],difference=z[0]))
              totals[model,extreme]=total
            lo,hi=totals['shared','min'],totals['shared','max']
            il,ih=(totals['independent','min'],totals['independent','max']) if y else (lo,hi)
            assert il <= lo <= hi <= ih
            bounds.append(dict(year=year,series_x=x,series_y=y,support=support,b=b,regime=regime,side=side,metric=metric,keys=len(selected),shared_min=lo,shared_max=hi,shared_sign=sign(lo,hi),independent_min=il,independent_max=ih,independent_sign=sign(il,ih),shared_width=hi-lo,independent_width=ih-il,width_reduction=(ih-il)-(hi-lo)))
    files = {
      'output_keys.csv':csv_bytes(['year','security_id','lag','signal','execution','status','conditional_volume',*SERIES],keys),
      'output_2019_2020_bounds.csv':csv_bytes(list(bounds[0]),bounds),
      'witness_2019_2020.csv':csv_bytes(list(witnesses[0]),witnesses),
    }
    log = f'input_sha256={SHA}\nrows_2019=584 rows_2020=597\nkeys_2019=218 keys_2020=214 Q_2019=25 Q_2020=49\nselftest=PASS\n'
    log += ''.join(f'{name} rows={data.count(bytes([10]))-1} bytes={len(data)} sha256={hashlib.sha256(data).hexdigest()}\n' for name,data in files.items())
    files['log_2019_2020.txt']=log.encode()
    for name,data in files.items():
        path=DIR/name
        if args.check:
            assert path.read_bytes()==data, f'mismatch: {name}'
        else:
            path.write_bytes(data)
    print(log, end='')
    print('check: PASS' if args.check else 'write: PASS')


if __name__ == '__main__':
    main()
