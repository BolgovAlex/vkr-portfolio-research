"""Independent exhaustive tests and read audit for R40 Terra A"""
import itertools
import json
import random
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path.cwd().resolve()
ROLE = ROOT/'research/hq_reviews/r40/results/terra_a'
sys.path.insert(0,str(ROLE))
import solver
import source
import run


def losses(p,k):
    sign=1 if p['side']=='BUY' else -1
    at_mark=sign*(10000+sign*3)*p['Q']*p['S']
    split=sign*(10000+sign*3)*(k*p['S']+(p['Q']-k)*p['L'])
    return split-at_mark


def exhaustive(positions):
    T=sum(p['Q']*p['S'] for p in positions)
    observed={}
    for vector in itertools.product(*(range(p['Q']+1) for p in positions)):
        d=sum(p['S']*k for p,k in zip(positions,vector))
        loss=sum(losses(p,k) for p,k in zip(positions,vector))
        observed.setdefault(d,set()).add(loss<=10*T)
    lo=min(d for d,flags in observed.items() if True in flags)
    fail=max((d for d,flags in observed.items() if False in flags),default=None)
    hi=0 if fail is None else min(d for d in observed if d>fail)
    return lo,fail,hi,observed


def inspect_synthetic(positions):
    lo,fail,hi,observed=exhaustive(positions)
    report=solver.solve(positions)
    assert report['status']=='OK'
    assert (report['minimum_cents'],report['max_failure_cents'],report['guarantee_cents'])==(lo,fail,hi)
    expected={'minimum':(True,lo),'max_failure':(False,fail),'guarantee':(True,hi)}
    mixed={d for d,flags in observed.items() if flags=={True,False}}
    assert ('ambiguity_pass' in report['vectors'])==bool(mixed)
    for tag,vector in report['vectors'].items():
        if vector is None:
            assert tag=='max_failure' and fail is None
            continue
        d=sum(p['S']*vector[p['security_id']] for p in positions)
        loss=sum(losses(p,vector[p['security_id']]) for p in positions)
        assert all(0<=vector[p['security_id']]<=p['Q'] for p in positions)
        passed=loss<=report['cap_units']
        if tag in expected:
            assert (passed,d)==expected[tag]
        else:
            assert d in mixed and passed==(tag=='ambiguity_pass')
    if fail is not None:
        for limits in ({'max_steps':0},{'max_steps':4*len(positions)+3},{'max_memory_bytes':0}):
            halted=solver.solve(positions,**limits)
            assert halted['status']=='UNKNOWN' and not halted['proof']['complete']
            for k,expected_value in zip(('minimum_cents','max_failure_cents','guarantee_cents'),(lo,fail,hi)):
                assert halted[k] is None
                interval=halted['intervals'][k]
                if interval is not None:
                    assert interval[0]<=expected_value<=interval[1],(k,interval,expected_value)
    return len(mixed)>0, hi>fail+1 if fail is not None else False, fail is None


def synthetic():
    r=random.Random(286177)
    cases=[]
    for _ in range(260):
        group=[]
        for i in range(r.randint(1,5)):
            s=r.choice((1,2,7,10,19,20,99,100,777,2500))
            side=r.choice(('BUY','SELL'))
            gap=r.randint(0,s//3)
            l=s+gap if side=='BUY' else s-gap
            group.append(dict(security_id=str(i),Q=r.randint(1,6),side=side,S=s,L=l))
        cases.append(group)
    exact=[dict(security_id='BUY',Q=50,side='BUY',S=20,L=21),dict(security_id='SELL',Q=50,side='SELL',S=20,L=19)]
    assert sum(losses(p,49) for p in exact)==10*sum(p['Q']*p['S'] for p in exact)
    assert inspect_synthetic(exact)==(True,True,False)
    assert solver.solve([])['status']=='NOT_APPLICABLE'
    counts=[0,0,0]
    for group in cases:
        a=inspect_synthetic(group)
        counts=[x+y for x,y in zip(counts,a)]
    print('260 exhaustive synthetic groups, ambiguity / gap / all-pass:', counts, 'plus inclusive cap exact case')


def source_audit():
    allowed={ROOT/p for p in source.PINS}
    touched=[]
    denied=set()
    def audit(event,args):
        if event != 'open' or not isinstance(args[0],str): return
        p=Path(args[0])
        assert p not in denied, ('forbidden alias or target was opened',p)
        if p.is_absolute() and p.is_relative_to(ROOT) and not p.is_relative_to(ROLE):
            assert p in allowed, ('unexpected data opening', p)
            touched.append(p)
    sys.addaudithook(audit)
    with tempfile.TemporaryDirectory() as name:
        temp=Path(name).resolve()
        original=solver.solve
        calls=[]
        def stop_limited(positions):
            calls.append(len(positions))
            return original(positions,max_steps=100)
        with patch.object(solver,'solve',new=stop_limited):
            assert run.main(ROOT,temp/'out')==0
        assert sorted(calls)==[13,14,14] and len(touched)==5 and set(touched)==allowed
        result=json.loads((temp/'out/status.json').read_text())
        assert (result['status'],result['unknown_threshold_groups'],result['transferred_r39_groups'])==('PARTIAL',3,6)
        assert all(result[k]==v for k,v in run.CONTEXT.items())
        assert {result[k] for k in ('submission','trading','transition_2020_03_02')} == {'STOP'}
        out=temp/'source'/source.R39_SOURCE
        out.parent.mkdir(parents=True)
        target=temp/'redirect'/out.name
        target.parent.mkdir()
        target.write_bytes((ROOT/source.R39_SOURCE).read_bytes())
        def reject(label,fragment):
            a=temp/label
            assert run.main(temp/'source',a)==2
            assert sorted(p.name for p in a.iterdir())==['status.json']
            result=json.loads((a/'status.json').read_text())
            assert result['status']=='STOP' and fragment in result['reason']
            assert result['key']['path']==source.R39_SOURCE
            assert all(result[k]==v for k,v in run.CONTEXT.items())
            assert {result[k] for k in ('submission','trading','transition_2020_03_02')} == {'STOP'}
        reject('missing','unavailable')
        out.write_bytes(b'changed')
        reject('changed','SHA mismatch')
        out.unlink()
        out.symlink_to(target)
        denied.update((out,target))
        reject('filelink','symlink')
        out.unlink()
        out.parent.rmdir()
        out.parent.symlink_to(target.parent,target_is_directory=True)
        reject('parentlink','symlink')
    print('Five input reads, 3 bounded calls with PARTIAL, 4 source tamper modes with complete STOP')


if __name__=='__main__':
    synthetic()
    source_audit()
