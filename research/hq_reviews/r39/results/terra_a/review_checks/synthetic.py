"""Полный независимый перебор искусственных покупок и продаж R39"""

from collections import defaultdict
from fractions import Fraction
from itertools import product
from pathlib import Path
from random import Random
from unittest.mock import patch
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from check import ROLE, exact_by_missing_depth
sys.path.insert(0,str(ROLE.resolve()))
import depth


def check(orders):
    positions=[{'security_id':str(i),'side':side,'Q':q,'S':mark,'L':limit}
               for i,(side,q,mark,limit,_) in enumerate(orders)]
    outcomes=defaultdict(set)
    turnover=sum(q*s for _,q,s,_,_ in orders)
    count=0
    touches=0
    for quantities in product(*(range(1+q) for _,q,_,_,_ in orders)):
        d=sum(k*o[2] for k,o in zip(quantities,orders))
        loss=sum((o[1]-k)*o[4] for k,o in zip(quantities,orders))
        touches+=loss==10*turnover
        outcomes[d].add(loss<=10*turnover)
        count+=1
    minimum=min(d for d,out in outcomes.items() if True in out)
    max_failure=max((d for d,out in outcomes.items() if False in out),default=None)
    guarantee=min(d for d in outcomes if d>max_failure) if max_failure is not None else 0
    ambiguous={d for d,out in outcomes.items() if len(out)==2}
    assert exact_by_missing_depth(orders)[:5]==(turnover,minimum,max_failure,guarantee,ambiguous)
    report=depth.analyze(positions,Fraction(9997,10000))
    assert tuple(report[k] for k in ('turnover_cents','min_depth_cents','max_failure_cents','guarantee_cents')) == (
        turnover,minimum,max_failure,guarantee)
    assert report['ambiguity_status']==('FOUND' if ambiguous else 'NONE')
    for kind,vector in report['vectors'].items():
        if vector is None:
            continue
        q_first=tuple(vector[str(i)] for i in range(len(orders)))
        d=sum(k*o[2] for k,o in zip(q_first,orders))
        assert all(0<=k<=o[1] for k,o in zip(q_first,orders))
        passed=sum((o[1]-k)*o[4] for k,o in zip(q_first,orders))<=10*turnover
        assert passed==(kind not in ('max_failure','ambiguity_fail'))
        if kind.startswith('ambiguity'):
            assert d in ambiguous
        else:
            assert d=={'minimum':minimum,'max_failure':max_failure,'guarantee':guarantee}[kind]
    return count,bool(ambiguous),max_failure is None,touches


def main():
    rng=Random(882001)
    seen=states=ambiguous_cases=no_failure=touches=0
    for _ in range(510):
        orders=[]
        for i in range(rng.randint(1,5)):
            side=rng.choice(('BUY','SELL'))
            mark=rng.choice((1,2,9,10,19,20,21,99,100,777,10000,99995))
            gap=rng.choice((0,mark//1000,mark//250,max(0,mark//20),max(0,mark//50)))
            limit=mark+gap if side=='BUY' else mark-gap
            quantity=rng.randint(1,5)
            weight=gap*(10003 if side=='BUY' else 9997)
            orders.append((side,quantity,mark,limit,weight))
        count,ambiguous,no_fail,exact=check(orders)
        seen+=1
        states+=count
        ambiguous_cases+=ambiguous
        no_failure+=no_fail
        touches+=exact
    assert (seen,states,ambiguous_cases,no_failure,touches)==(510,132107,52,243,0)
    # Отдельная точная граница 10 б.п. при совместной покупке и продаже
    assert check([('BUY',50,20,21,10003),('SELL',50,20,19,9997)])==(2601,True,False,1)
    print('PASS 510 independent synthetic groups, 132107 vectors, 52 ambiguous groups, 243 without failures')
    print('PASS 2601 additional vectors at an exact fee-dependent cap')


if __name__=='__main__':
    if sys.argv[1:]==['--force-fallback']:
        with patch.object(depth,'MAX_HALF_STATES',0):
            main()
    elif len(sys.argv)==1:
        main()
    else:
        raise SystemExit('usage: synthetic.py [--force-fallback]')
