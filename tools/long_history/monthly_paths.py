"""Measure continuous same-label month paths in the long candidate stock panel."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[2]
MARKET=ROOT/'data/long_history/market'
LOCAL=ROOT/'.research_work/long_history/prices'
REPORT=ROOT/'research/long_history'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    session=pd.read_csv(MARKET/'sessions.csv')
    session=session.loc[session.in_target_window,['date','is_month_end']].reset_index(drop=True)
    session['session_position']=session.index
    path=LOCAL/'member_daily.parquet'
    data=pd.read_parquet(path,columns=['ticker','date','adj_close','valid_adj_close_row','nontrade_union'])
    data.date=pd.to_datetime(data.date).dt.strftime('%Y-%m-%d')
    data=data.merge(session,on='date',how='left',validate='many_to_one')
    assert not data[['ticker','date']].duplicated().any()
    assert data.session_position.notna().all()
    data=data.sort_values(['ticker','session_position'],ignore_index=True)
    data['member_seq']=data.groupby('ticker').cumcount()
    data['invalid_cumulative']=(~data.valid_adj_close_row).groupby(data.ticker).cumsum()
    endpoints=data.loc[data.is_month_end].copy()
    dates=pd.read_csv(MARKET/'monthly_signals.csv')
    next_dates=dates.set_index('date').label_end_date
    endpoints['next_month_end']=endpoints.date.map(next_dates)
    future=endpoints[['ticker','date','adj_close','valid_adj_close_row','member_seq','session_position','invalid_cumulative']].rename(
        columns={'date':'next_month_end',**{key:'end_'+key for key in
        ['adj_close','valid_adj_close_row','member_seq','session_position','invalid_cumulative']}})
    compare=endpoints.merge(future,on=['ticker','next_month_end'],how='left',validate='one_to_one')
    span=compare.end_session_position-compare.session_position
    interrupted=(compare.end_member_seq-compare.member_seq).ne(span)
    disallowed=(compare.end_invalid_cumulative-compare.invalid_cumulative).ne(0)
    no_endpoint=compare.end_session_position.isna()
    bad_endpoint=~compare.end_valid_adj_close_row.eq(True)
    # Target-era source-to-PERMNO conflict documented in universe.md.
    issuer_conflict=compare.ticker.eq('UAWGQ-200303')
    compare['outcome_status']=np.select([
        compare.next_month_end.isna(),issuer_conflict,~compare.valid_adj_close_row,no_endpoint,bad_endpoint,
        interrupted,disallowed
    ],['right_censored_at_end_2025','known_identity_conflict','invalid_signal_quote','next_month_member_price_unknown_or_exited',
       'invalid_next_quote','membership_interrupted','quote_gap_or_halt_within_month'],
     default='source_ratio_candidate')
    usable=compare.outcome_status.eq('source_ratio_candidate')
    compare['next_month_provider_adjusted_ratio_minus_one']=np.where(
        usable,compare.end_adj_close/compare.adj_close-1,np.nan)
    ratio=compare.next_month_provider_adjusted_ratio_minus_one
    compare['extreme_ratio_requires_review']=ratio.lt(-.8)|ratio.gt(2)
    compare['identity_admitted']=False
    compare['execution_admitted']=False
    compare['model_data_admitted']=False
    assert len(compare)==156559 and compare.date.nunique()==312
    assert not compare[['ticker','date']].duplicated().any()
    assert compare.next_month_provider_adjusted_ratio_minus_one.notna().equals(usable)
    assert np.isfinite(compare.loc[usable,'next_month_provider_adjusted_ratio_minus_one']).all()
    dest=LOCAL/'verified_path_candidates_monthly.parquet'
    compare[['ticker','date','next_month_end','outcome_status','next_month_provider_adjusted_ratio_minus_one',
             'identity_admitted','execution_admitted','model_data_admitted','extreme_ratio_requires_review']].to_parquet(dest,index=False)
    counts=pd.crosstab(compare.date,compare.outcome_status)
    counts.insert(0,'member_count',counts.sum(axis=1))
    counts.to_csv(REPORT/'monthly_price_paths.csv')
    summary={'status':'completed_candidate_path_audit','source_model_admission':False,'fits':0,'rows':len(compare),
             'months':len(counts),'reasons':{k:int(v) for k,v in compare.outcome_status.value_counts().items()},
             'months_with_candidate_ratio':int(compare.loc[usable,'date'].nunique()),
             'min_candidates_per_nonterminal_month':int(counts.iloc[:-1]['source_ratio_candidate'].min()),
             'max_candidates_per_nonterminal_month':int(counts.iloc[:-1]['source_ratio_candidate'].max()),
             'extreme_ratios_flagged_le_minus_80_or_gt_200_pct':int(compare.extreme_ratio_requires_review.sum()),
             'input':{'path':path.relative_to(ROOT).as_posix(),'sha256':sha(path)},
             'output':{'path':dest.relative_to(ROOT).as_posix(),'sha256':sha(dest)},
             'limits':'Same source label continuity, a monthly quality diagnostic. Exits are preserved as unresolved here; later observed trading and verified settlement require separate evidence. No filling, no zero delisting loss, no nominal or issuer identity certification.'}
    (REPORT/'monthly_price_paths.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf8')
    print(summary)

if __name__=='__main__':
    main()
