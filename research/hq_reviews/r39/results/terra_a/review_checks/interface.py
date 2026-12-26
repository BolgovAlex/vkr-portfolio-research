"""Внешняя проверка интерфейса R39, путей чтения и явных отказов"""

import copy
import csv
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from check import ROLE, POSITIONS, TRIAL, PAST_CODE, exact_by_missing_depth, cents, key, orders
ROOT = Path.cwd().resolve()
sys.path.insert(0,str(ROOT/ROLE))
import run
import source
import depth

PERMITTED = {ROOT/p for p in (POSITIONS,TRIAL,PAST_CODE)}
opened = []
denied = set()

def hooks(event,args):
    if event!='open' or not isinstance(args[0],str):
        return
    path = Path(args[0])
    assert path not in denied, ('opened linked alias/target',path)
    if path.is_absolute() and path.is_relative_to(ROOT) and not path.is_relative_to(ROOT/ROLE):
        assert path in PERMITTED, ('opened disallowed dependency',path)
        opened.append(path)

sys.addaudithook(hooks)

def saved():
    with (ROOT/TRIAL).open(newline='',encoding='utf-8') as f:
        return list(csv.DictReader(f))

def packed(raw,before):
    result = {}
    for r in raw:
        k = key(r)
        change = int(r['cash_limited_signed'])
        if change==0:
            continue
        mark=cents(before[k]['mark_usd'])
        if change > 0:
            limit=105*mark//100
            result[k]=('BUY',change,mark,limit,10003*(limit-mark))
        else:
            limit=(95*mark+99)//100
            result[k]=('SELL',-change,mark,limit,9997*(mark-limit))
    return result

def verify_altered():
    _,before,_,_=orders()
    rows=saved()
    from random import Random
    Random(24019).shuffle(rows)
    h_changed=b_changed=0
    for r in rows:
        k=key(r)
        if k[0]=='B' and int(r['cash_limited_signed'])>0:
            r['cash_limited_signed']='0'
            b_changed+=1
        if k[0]=='H' and h_changed==0 and int(r['cash_limited_signed'])>0:
            r['cash_limited_signed']='+3'
            r['neighbor_role_extra_field']='usable'
            h_changed+=1
    assert (h_changed,b_changed)==(1,11)
    expected_orders=packed(rows,before)
    opened.clear()
    result=run.evaluate(ROOT,rows)
    assert opened==[ROOT/POSITIONS,ROOT/PAST_CODE]
    assert len(result)==9
    for r in result:
        side=r['side']
        group=[o for k,o in expected_orders.items() if k[0]==r['model'] and (side=='ALL' or o[0]==side)]
        if not group:
            assert r['model']=='B' and side=='BUY'
            assert r['status']==r['minimum_usd']==r['max_failure_usd']==r['guarantee_usd']=='NOT_APPLICABLE'
            assert r['turnover_usd']=='0.00' and r['actual_depth']=='UNKNOWN'
        else:
            turnover, minimum, failure, guarantee, ambiguous, _=exact_by_missing_depth(group)
            assert tuple(cents(r[c]) for c in ('turnover_usd','minimum_usd','max_failure_usd','guarantee_usd'))==(turnover,minimum,failure,guarantee)
            assert r['ambiguity_status']==('FOUND' if ambiguous else 'NONE')
    assert result==run.evaluate(ROOT,list(reversed(rows)))
    # Проверки жестких отказов через публичный API
    variants=[rows+[rows[0].copy()],rows[:-1]]
    for field,value in (('model','Z'),('signal','2020-03-02'),('security_id','outer'),('cash_limited_signed','-1.0'),('cash_limited_signed','-999999')):
        varied=copy.deepcopy(rows)
        varied[0][field]=value
        variants.append(varied)
    varied=copy.deepcopy(rows)
    next(r for r in varied if before[key(r)]['active']=='False')['cash_limited_signed']='0'
    variants.append(varied)
    for alternative in variants:
        try:
            run.evaluate(ROOT,alternative)
        except source.Stop as e:
            assert e.status=='STOP'
        else:
            raise AssertionError('bad package was accepted')
    with patch.object(depth,'MAX_HALF_STATES',1), patch.object(depth,'MAX_COMPLEMENT_NODES',0):
        refused=run.evaluate(ROOT,rows)
    unknown=[r for r in refused if r['status']=='UNKNOWN']
    assert len(unknown)==8
    for r in unknown:
        assert r['reason']=='RESOURCE_LIMIT' and r['ambiguity_status']=='UNKNOWN'
        assert r['minimum_usd']==r['max_failure_usd']==r['guarantee_usd']=='UNKNOWN'
    print('PASS real public API: alternative values, order independent, empty BUY, eight explicit invalid packages, limited UNKNOWN')

def verify_cli_and_stops():
    with tempfile.TemporaryDirectory() as tmp:
        temp=Path(tmp).resolve()
        output=temp/'out'
        opened.clear()
        assert run.main(ROOT,output)==0
        assert opened==[ROOT/TRIAL,ROOT/POSITIONS,ROOT/PAST_CODE]
        assert {f.name for f in output.iterdir()}=={f.name for f in (ROOT/ROLE/'output').iterdir()}
        for p in output.iterdir():
            assert p.read_bytes()==(ROOT/ROLE/'output'/p.name).read_bytes()
        done=json.loads((output/'status.json').read_text())
        testroot=temp/'fixture'
        path=testroot/TRIAL
        path.parent.mkdir(parents=True)
        other=temp/'other'
        other.mkdir()
        target=other/'trial.csv'
        target.write_bytes((ROOT/TRIAL).read_bytes())
        def check(name,text):
            stopped=temp/name
            assert run.main(testroot,stopped)==2
            assert {f.name for f in stopped.iterdir()}=={'status.json'}
            status=json.loads((stopped/'status.json').read_text())
            assert status['status']=='STOP' and text in status['reason'] and status['key']['path']==str(TRIAL)
            for k,v in run.CONTEXT.items():
                assert status[k]==done[k]==v
        check('missing','unavailable')
        path.write_text('review tamper')
        check('changed','SHA mismatch')
        path.unlink()
        path.symlink_to(target)
        denied.update({target,path})
        check('filelink','symlink')
        path.unlink()
        path.parent.rmdir()
        path.parent.symlink_to(other,target_is_directory=True)
        check('parentlink','symlink')
    print('PASS actual runtime open audit, six identical artifacts, four CLI STOP variants with complete status')

if __name__=='__main__':
    verify_altered()
    verify_cli_and_stops()
