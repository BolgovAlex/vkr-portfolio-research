#!/usr/bin/env python3
"""Author's checks on already-built R25 outputs, without running a trade path."""
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path


def rows(path):
    with path.open(newline='',encoding='utf-8') as f:
        return list(csv.DictReader(f,strict=True))


def index(records,fields):
    result={}
    for row in records:
        key=tuple(row[x] for x in fields)
        assert key not in result,('duplicate',key)
        result[key]=row
    return result


def positive(value):
    try:
        n=Decimal(value)
        return n.is_finite() and n>0
    except InvalidOperation:
        return False


def exactly_one(value):
    try:
        n=Decimal(value)
        return n.is_finite() and n==1
    except InvalidOperation:
        return False


def check(root,out):
    base=root/'research/hq_reviews/r25'
    inputs=base/'inputs'
    windows={k[0]:v for k,v in index(rows(inputs/'windows.csv'),('signal',)).items()}
    sessions=defaultdict(list)
    ids=defaultdict(list)
    for row in rows(inputs/'sessions.csv'):
        sessions[row['signal']].append(row['date'])
    for row in rows(inputs/'universe.csv'):
        ids[row['signal']].append(row['security_id'])
    expected={(signal,d,sid) for signal in windows for d in sessions[signal] for sid in ids[signal]}
    assert len(windows)==12 and len(expected)==10319
    closes=index(rows(out/'closes.csv'),('signal','date','security_id'))
    assert closes.keys()==expected
    unknown=set()
    for key,row in closes.items():
        n=int(row['source_rows'])
        valid=(n==1 and row['source_status']=='conditional_nominal_vendor_close' and
               positive(row['source_close_usd']) and exactly_one(row['share_factor_from_anchor']) and
               row['cash_failure']=='false' and row['basis_failure']=='false')
        assert row['unit']=='USD' and row['unit_evidence']=='nominal_close_candidate_usd'
        if valid:
            assert row['admissible']=='OK' and row['admissible_close_usd']==row['source_close_usd'] and not row['reason']
        else:
            assert row['admissible']=='UNKNOWN' and not row['admissible_close_usd'] and row['reason']
            unknown.add(key)
    execution=index(rows(out/'execution.csv'),('signal','date','security_id'))
    expected_execution={(signal,windows[signal]['execution'],sid) for signal in windows for sid in ids[signal]}
    assert len(expected_execution)==490 and execution.keys()==expected_execution
    assert all(row==closes[key] for key,row in execution.items())
    issues=rows(out/'issues.csv')
    unknown_issues=[(r['signal'],r['date'],r['security_id']) for r in issues
                    if r['scope']=='close' and r['status']=='UNKNOWN']
    assert len(unknown_issues)==len(set(unknown_issues)) and set(unknown_issues)==unknown
    checks=index(rows(out/'r21_checks.csv'),('signal','date','security_id'))
    refs={}
    for signal in ('2019-12-31','2020-01-31'):
        for row in rows(root/'research/hq_reviews/r21/market'/signal/'closes.csv'):
            if row['date']<='2020-02-03':
                key=(signal,row['date'],row['security_id'])
                assert key not in refs
                refs[key]=row
    assert refs.keys()==checks.keys()
    for key,ref in refs.items():
        actual=closes[key]
        assert checks[key]['status']=='OK' and actual['source_rows']=='1'
        assert Decimal(ref['close_usd'])==Decimal(actual['source_close_usd'])
        assert ref['status']==actual['source_status']
    pilot=index(rows(out/'pilot_checks.csv'),('model','signal','date','security_id'))
    expected_pilot={}
    for model in ('H','B','M'):
        folder=base/'pilot/nominal'/model
        submitted=index(rows(folder/'submitted.csv'),('model','signal','execution','security_id'))
        fills=index(rows(folder/'fills.csv'),('model','signal','execution','security_id'))
        assert submitted.keys()==fills.keys()
        for key,order in submitted.items():
            mod,signal,d,sid=key
            fill=fills[key]
            assert d==windows[signal]['execution']
            qty,actual=int(order['signed_order']),int(fill['archived_fill'])
            assert qty and (actual==0 or actual==qty)
            result_key=(mod,signal,d,sid)
            if actual:
                close=execution[signal,d,sid]
                assert close['admissible']=='OK'
                value=Fraction(fill['fill_price_usd'])
                assert value==Fraction(close['admissible_close_usd'])
                assert (1 if qty>0 else -1)*(Fraction(order['order_limit_usd'])-value)>=0
                expected_pilot[result_key]='OK'
            else:
                expected_pilot[result_key]='NOT_FILLED'
    assert pilot.keys()==expected_pilot.keys()
    assert all(pilot[k]['status']==v for k,v in expected_pilot.items())
    hashes=json.loads((out/'input_hashes.json').read_text(encoding='utf-8'))
    for name,record in hashes.items():
        actual=hashlib.sha256((root/name).read_bytes()).hexdigest()
        assert record['status']=='OK' and actual==record['observed_sha256']==record['expected_sha256']
    report=json.loads((out/'summary.json').read_text(encoding='utf-8'))
    counts=Counter(r['status'] for r in issues)
    expected_status='STOP' if counts['STOP'] else 'UNKNOWN' if counts['UNKNOWN'] else 'PASS'
    assert report['status']==expected_status and report['closes']==len(closes)
    assert report['execution']==len(execution) and report['unknown']==len(unknown)
    assert report['r21_rows']==len(refs) and report['pilot_rows']==len(pilot)
    print('PASS author checks:',len(closes),'daily keys,',len(execution),'execution keys,',len(unknown),'UNKNOWN,',
          len(refs),'R21 rows,',len(pilot),'saved pilot orders,',len(hashes),'input SHA')


if __name__=='__main__':
    if len(sys.argv)!=3:
        raise SystemExit('usage: verify_output.py REPOSITORY_ROOT OUTPUT')
    check(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
