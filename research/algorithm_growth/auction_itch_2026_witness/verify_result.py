#!/usr/bin/env python3
"""Check saved result rows against the frozen cohort and recompute group totals."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLOSE_NS = 16*3600*10**9


def main():
    result=json.loads((HERE/'result.json').read_text())
    universe_bytes=(HERE/'universe.csv').read_bytes()
    receipt=json.loads((HERE/'universe-receipt.json').read_text())
    if hashlib.sha256(universe_bytes).hexdigest()!=receipt['frozen_universe_sha256']:
        raise ValueError('cohort hash mismatch')
    with (HERE/'universe.csv').open(newline='') as f:
        universe=list(csv.DictReader(f))
    coverage=result['coverage']; rows=coverage['rows']; summary=coverage['summary']
    expected={(r['ticker'],r['security_id'],r['cusip']) for r in universe}
    actual={(r['ticker'],r['security_id'],r['cusip']) for r in rows}
    if len(rows)!=424 or len(actual)!=424 or actual!=expected:
        raise ValueError('result universe mismatch')
    for row in rows:
        directory=row['directory']; status=row['directory_status']; listing=row['listing_status']; qstatus=row['q_status']; crosses=row['crosses']
        if status!='unique':
            if directory is not None or listing!='unknown' or qstatus!='not_assessed':
                raise ValueError('non-unique directory incorrectly classified')
            continue
        if directory is None or directory['first_time_ns']>CLOSE_NS:
            raise ValueError('invalid unique directory')
        category,auth=directory['category'],directory['authenticity']
        expected_listing = ('unknown' if not category.strip() or not category.isprintable() or auth not in ('P','T') else
                            'not_nasdaq' if category not in ('Q','G','S') else
                            'not_production' if auth!='P' else 'nasdaq_production')
        if listing!=expected_listing:
            raise ValueError('listing classification mismatch')
        close_h=row['last_h_by_1600']
        if close_h is not None and (close_h['time_ns']>CLOSE_NS or row['h_history_status']!='monotone'):
            raise ValueError('invalid H state at close')
        for q in crosses:
            if bool(q['matching_b_sequences'])!=q['matching_b_seen']:
                raise ValueError('B status inconsistent')
            h=q['last_h_before_q']
            if h is not None and (h['sequence']>=q['sequence'] or h['time_ns']>q['time_ns'] or row['h_history_status']!='monotone'):
                raise ValueError('H does not precede Q')
        badkey=any(q['symbol']!=row['ticker'] or q['locate']!=directory['locate'] for q in crosses)
        if not crosses:
            expected_q='missing'
        elif badkey:
            expected_q='ambiguous_key'
        elif len(crosses)>1:
            expected_q='multiple'
        else:
            q=crosses[0]
            if q['sequence']<=directory['first_sequence'] or q['time_ns']<directory['first_time_ns']:
                expected_q='directory_not_known_at_q'
            elif q['matching_b_seen']:
                expected_q='matching_b'
            elif not q['price_raw_1e4'] or not q['shares']:
                expected_q='zero_price_or_volume'
            else:
                expected_q='positive'
        if qstatus!=expected_q:
            raise ValueError('Q classification mismatch')
    for field,key in (('directory_status','directory_status_counts'),('listing_status','listing_status_counts')):
        counts=Counter(r[field] for r in rows)
        if any(value!=counts[name] for name,value in summary[key].items()) or sum(summary[key].values())!=424:
            raise ValueError('group count mismatch')
    listed=[r for r in rows if r['listing_status']=='nasdaq_production']
    counts=Counter(r['q_status'] for r in listed)
    if summary['nasdaq_production_denominator']!=len(listed) or any(value!=counts[name] for name,value in summary['q_status_counts_among_nasdaq_production'].items()) or sum(summary['q_status_counts_among_nasdaq_production'].values())!=len(listed):
        raise ValueError('listed Q group count mismatch')
    wanted=('AAPL','MSFT','NVDA','AMZN')
    targets={r['ticker']:r for r in rows if r['ticker'] in wanted}
    if len(targets)!=4 or result['fixed_four']!={name:targets[name] for name in wanted}:
        raise ValueError('fixed four mismatch')
    print('OK: 424 cohort rows, group totals, four controls and saved record consistency')


if __name__=='__main__':
    main()
