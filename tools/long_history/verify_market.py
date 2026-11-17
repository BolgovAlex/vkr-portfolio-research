"""Independently check the long-window calendar and overlap with frozen v1."""
import csv
import hashlib
import json
from math import isclose
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
MARKET=ROOT/'data/long_history/market'


def rows(path):
    with path.open(encoding='utf8',newline='') as f:
        return list(csv.DictReader(f))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    manifest=json.loads((MARKET/'manifest.json').read_text(encoding='utf8'))
    for item in manifest['outputs']:
        path=ROOT/item['path']
        assert path.is_file() and sha(path)==item['sha256']
    days=rows(MARKET/'sessions.csv')
    dates=[row['date'] for row in days]
    assert dates==sorted(set(dates)) and len(dates)==6791
    target=[row for row in days if row['in_target_window']=='True']
    assert len(target)==6539 and target[0]['date']=='2000-01-03' and target[-1]['date']=='2025-12-31'
    by_date={row['date']:row for row in target}
    month_ends={row['date'][:7]:row['date'] for row in target}
    monthly=rows(MARKET/'monthly_signals.csv')
    assert len(month_ends)==len(monthly)==312
    for index,row in enumerate(monthly):
        assert row['date']==month_ends[row['month']]
        if index==len(monthly)-1:
            assert not row['label_end_date'] and not row['spy_next_month_total_return_proxy']
        else:
            following=monthly[index+1]['date']
            expected=float(by_date[following]['adjusted_close'])/float(by_date[row['date']]['adjusted_close'])-1
            assert following==row['label_end_date']
            assert isclose(float(row['spy_next_month_total_return_proxy']),expected,abs_tol=1e-14)
    before=ROOT/'data/release_v1/market_inputs'
    overlap=[row for row in target if '2007-01-01'<=row['date']<='2021-12-31']
    old=rows(before/'benchmark_daily.csv')
    assert [row['date'] for row in overlap]==[row['date'] for row in old]
    previous_rf=rows(before/'cash_daily.csv')
    assert [row['date'] for row in previous_rf]==[row['date'] for row in overlap]
    assert all(isclose(float(a['rf_fraction']),float(b['cash_return_fraction']),abs_tol=1e-15) for a,b in zip(overlap,previous_rf))
    # Yahoo can revise adjusted levels. Compare overlap returns, preserve any revision.
    differences=[abs(float(a['spy_total_return_proxy'])-float(b['total_return_proxy'])) for a,b in zip(overlap[1:],old[1:])]
    result={'status':'PASS','target_sessions':len(target),'monthly_closes':len(monthly),
            'v1_spy_and_cash_exact_date_overlap':len(overlap),'v1_cash_value_overlap_exact':True,
            'v1_max_abs_spy_return_difference':max(differences),
            'v1_spy_abs_difference_gt_1bp':sum(value>1e-4 for value in differences),
            'models_fitted':0}
    path=ROOT/'research/long_history/market_review.json'
    path.write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    print(json.dumps(result))


if __name__=='__main__':
    main()
