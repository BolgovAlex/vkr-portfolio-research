"""Check long-history artifacts against the exact signal and session grids."""
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT=Path(__file__).resolve().parents[2]
REPORT=ROOT/'research/long_history'
MKT=ROOT/'data/long_history/market'
LOCAL=ROOT/'.research_work/long_history/prices'


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda:f.read(1024*1024), b''):
            h.update(part)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def main():
    checks={}
    def check(name,condition):
        checks[name]=bool(condition)
        if not checks[name]:
            raise ValueError(name)

    dates=pd.read_csv(MKT/'sessions.csv')
    dates=dates.loc[dates.in_target_window]
    months=pd.read_csv(MKT/'monthly_signals.csv')
    universe=read(REPORT/'universe_manifest.json')['summary']
    source=read(ROOT/'data/long_history/prices/member_price_manifest.json')
    paths=read(REPORT/'monthly_price_paths.json')
    for row in [*source['outputs'],*source['local_candidate_views'],paths['input'],paths['output']]:
        file=ROOT/row['path']
        check('sha '+row['path'],sha(file)==row['sha256'])

    quotes=pd.read_parquet(LOCAL/'member_daily.parquet',
        columns=['ticker','date','close','adj_close','nontrade_union','valid_close_row','valid_adj_close_row',
                 'valid_ohlcv_row','identity_admitted','execution_admitted'])
    quotes.date=pd.to_datetime(quotes.date).dt.strftime('%Y-%m-%d')
    check('daily candidate cardinality',len(quotes)==universe['daily_candidate_rows']==3281184)
    check('unique keys',not quotes[['ticker','date']].duplicated().any())
    check('all sessions represented',set(quotes.date)==set(dates.date))
    check('no non-trade close or adjusted close',
          quotes.loc[quotes.nontrade_union,['close','adj_close']].isna().all().all())
    check('no execution or identity admission',not quotes[['identity_admitted','execution_admitted']].any().any())
    check('OHLCV implies admissible numeric close',quotes.loc[quotes.valid_ohlcv_row,'valid_close_row'].all())
    check('SVB blocked 10/13/14 March after verified halt',quotes.loc[
        quotes.ticker.eq('SIVB') & quotes.date.isin(['2023-03-10','2023-03-13','2023-03-14']),'nontrade_union'].tolist()==[True,True,True])

    mkeys=quotes.loc[quotes.date.isin(months.date),['ticker','date']]
    supplied=pd.read_csv(ROOT/'data/long_history/universe/monthly_membership.csv.gz',
                         dtype=str,usecols=['ticker','date'],keep_default_na=False)
    check('exact source monthly keys',mkeys.sort_values(['ticker','date'],ignore_index=True).equals(
        supplied.sort_values(['ticker','date'],ignore_index=True)))
    outcomes=pd.read_parquet(LOCAL/'verified_path_candidates_monthly.parquet')
    coverage=outcomes.outcome_status.value_counts().to_dict()
    check('all monthly candidates retained',len(outcomes)==len(mkeys)==universe['candidate_rows'])
    check('outcome count identities',coverage==paths['reasons'] and sum(coverage.values())==len(outcomes))
    check('Dec2025 only administratively censored',outcomes[outcomes.date.eq('2025-12-31')].outcome_status.eq(
        'right_censored_at_end_2025').all() and coverage['right_censored_at_end_2025']==503)
    check('no research, identity or execution admission',
          not outcomes[['model_data_admitted','execution_admitted','identity_admitted']].any().any())
    for name,first,last in [('early','2000-01-01','2006-12-31'),('overlap','2007-01-01','2021-12-31'),
                            ('late','2022-01-01','2025-12-31')]:
        part=quotes.loc[quotes.date.between(first,last)]
        check(f'{name}_has_expected_and_observed',len(part)>0 and part.valid_close_row.any())
    output={'status':'PASS' if all(checks.values()) else 'FAIL','checks':checks,
            'checked':len(checks),'price_rows':len(quotes),'valid_close_rows':int(quotes.valid_close_row.sum()),
            'valid_adjusted_close_rows':int(quotes.valid_adj_close_row.sum()),
            'numeric_ohlcv_rows':int(quotes.valid_ohlcv_row.sum()),'nontrade_flagged_rows':int(quotes.nontrade_union.sum()),
            'model_admission':False,'models_fitted':0}
    (REPORT/'integration_review.json').write_text(json.dumps(output,indent=2)+'\n',encoding='utf8')
    print({key:value for key,value in output.items() if key!='checks'})
    assert output['status']=='PASS'

if __name__=='__main__':
    main()
