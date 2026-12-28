"""Mutate copies of actual M2 records and frozen solver inputs in memory only."""
import argparse
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import review as check

parser=argparse.ArgumentParser(description=__doc__)
for name in ['base','work','source','out']:
    parser.add_argument('--'+name,required=True,type=Path)
args=parser.parse_args()
case=check.read(args.source/'inputs.json')['cases']
book=check.read(args.work/'run/identity.json')
data,digest=check.read_payload(args.work,'identity')
check.equal(digest,case['identity']['sha256'],'control tape')
dates=list(data['clocks'])
signals=list(data['signals'])
trades=check.csv_rows(args.base/'research/s04_next/trade_dates.csv','trade_date')
dates_cash={t:r['candidate_first_open_with_proceeds'] for t,r in trades.items()}
results={}


def ledger(x):
    return check.daily_check(x,data,dates,signals,dates_cash)


def bind(tape,label):
    raw=check.encoded(tape)
    check.equal(check.sha256(raw).hexdigest(),case[label]['sha256'],'payload hash')


def reject(label,fn):
    try:
        fn()
    except ValueError as exc:
        results[label]=str(exc).split(' ')[0:2]
    else:
        raise ValueError('accepted '+label)


ledger(book)
for k in ['full1','full2']:
    tape,_=check.read_payload(args.work,k)
    bind(tape,k)
    other='full1' if k=='full2' else 'full2'
    check.equal(case[k]['weight'],case[other]['weight'],'equal-mass substitution')
    tape['label']=other
    reject(k+'_as_'+other,lambda:bind(tape,other))
bad={**book,'weight':'1/9'}
reject('identity_gets_probability',lambda:check.metadata('identity',bad))
bad=deepcopy(book)
bad['fills'][0][4]=str(Decimal(bad['fills'][0][4])+Decimal('0.01'))
reject('first_fee_plus_one_cent',lambda:ledger(bad))
bad=deepcopy(book)
bad['fills'][0][0]=dates[2]
reject('first_execution_delayed',lambda:ledger(bad))
bad=deepcopy(book)
entry=next(row for row in bad['daily'] if Decimal(row['dividend_receivables_usd'])>0)
entry['dividend_receivables_usd']='0'
reject('right_removed',lambda:ledger(bad))
bad=deepcopy(book)
entry=next(row for row in bad['daily'] if Decimal(row['unsettled_sales_usd'])>0)
entry['settled_cash_usd']=str(Decimal(entry['settled_cash_usd'])+Decimal(entry['unsettled_sales_usd']))
entry['unsettled_sales_usd']='0'
reject('premature_release_same_NAV',lambda:ledger(bad))
short=check.through(book,check.CUT)
check.compare(short,book)
short['daily'].pop()
reject('prefix_without_last_close',lambda:check.compare(short,book))
out={'mutations_rejected':len(results),'tests':sorted(results),'new_optimizations':0}
args.out.write_text(json.dumps(out,indent=2,sort_keys=True)+'\n')
print(out)
