"""Полная проверка измененного пакета с двумя акциями на каждую покупку"""

import csv
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
from check import ROLE, TRIAL, cents, exact_by_missing_depth, orders
sys.path.insert(0,str(ROLE.resolve()))
import run


def main():
    root=Path.cwd()
    original,*_=orders()
    independent={}
    for (model,signal,sid),(direction,quantity,mark,limit,weight) in original.items():
        independent[(model,signal,sid)] = (direction,2*quantity if direction=='BUY' else quantity,mark,limit,weight)
    with TRIAL.open(newline='',encoding='utf-8') as file:
        packet=list(csv.DictReader(file))
    for row in packet:
        if row['cash_limited_signed']=='1':
            row['cash_limited_signed']='2'
    actual=run.evaluate(root,packet)
    assert len(actual)==9
    for row in actual:
        model,side=row['model'],row['side']
        group=[o for k,o in independent.items() if k[0]==model and (side=='ALL' or o[0]==side)]
        turnover,minimum,maxfail,guarantee,ambiguous,states=exact_by_missing_depth(group)
        assert row['status']=='OK', (model,side,row['status'],row['reason'])
        assert tuple(cents(row[c]) for c in ('turnover_usd','minimum_usd','max_failure_usd','guarantee_usd'))==(turnover,minimum,maxfail,guarantee)
        assert row['ambiguity_status']==('FOUND' if ambiguous else 'NONE')
        print('PASS doubled buys',model,side,'vectors:',states,'ambiguous depths:',len(ambiguous))


if __name__=='__main__':
    main()
