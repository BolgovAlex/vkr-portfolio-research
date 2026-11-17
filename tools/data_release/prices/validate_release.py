"""Strict, reproducible checks of the published data lanes; never fits models."""
from pathlib import Path
import json,hashlib
import pandas as pd
import numpy as np
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'data/release_v1/prices';REP=ROOT/'research/data_release_v1/prices'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    manifest=json.loads((OUT/'component_manifest.json').read_text('utf8'))
    p=pd.read_parquet(OUT/'daily_panel.parquet');a=pd.read_csv(OUT/'admission.csv',keep_default_na=False)
    identity=pd.read_csv(ROOT/'data/release_v1/identity/security_master.csv',keep_default_na=False)
    for col in ['internal_missing_sessions','extreme_adjusted_edges','cash_events','cash_matched_events','execution_cash_events','execution_cash_matched_events','execution_rows']:a[col]=pd.to_numeric(a[col],errors='coerce')
    for col in ['complex_factor','full_normalization_chain']:a[col]=a[col].astype(str).str.lower().eq('true')
    e=pd.read_csv(OUT/'events.csv.gz',keep_default_na=False);m=pd.read_parquet(OUT/'monthly_panel.parquet')
    sessions=pd.read_csv(ROOT/'data/release_v1/market_inputs/sessions.csv');s=set(sessions.session_date)
    checks=[]
    def check(name,ok,detail=''):
        checks.append({'check':name,'passed':bool(ok),'detail':detail})
    check('unique security/source/date records',not p.duplicated(['source_symbol','date']).any())
    check('prices restricted to allowed2007-2021 period',p.date.between('2007-01-01','2021-12-31').all())
    check('all rows are exchange sessions',p.date.isin(s).all())
    check('broad analytical universe >=300',a.analytical_admitted.sum()>=300,str(a.analytical_admitted.sum()))
    check('admitted adjusted closes finite positive',(np.isfinite(p.loc[p.analytical_admitted,'adjusted_close'])&(p.loc[p.analytical_admitted,'adjusted_close']>0)).all())
    check('no unresolved terminal endpoints in analytical lane',(a.loc[a.analytical_admitted,'last_date']=='2021-12-31').all())
    check('no internal session gaps in analytical lane',(a.loc[a.analytical_admitted,'internal_missing_sessions']==0).all())
    check('no extreme adjusted edges in analytical lane',(a.loc[a.analytical_admitted,'extreme_adjusted_edges']==0).all())
    check('no execution without analytical admission',(~p.execution_admitted|p.analytical_admitted).all())
    check('nominal execution prices withheld in quarantine',p.loc[~p.execution_admitted,['open_nominal','high_nominal','low_nominal','close_nominal']].isna().all().all())
    x=p[p.execution_admitted]
    check('execution OHLC positive and ordered',((x.low_nominal>0)&(x.high_nominal>=x[['open_nominal','close_nominal','low_nominal']].max(axis=1)-1e-6)&(x.low_nominal<=x[['open_nominal','close_nominal','high_nominal']].min(axis=1)+1e-6)).all())
    check('nominal reconstruction matches documented source factor',np.allclose(x.open_nominal,x.open_provider*x.source_split_normalization_factor,rtol=1e-12))
    check('all execution interval cash events have matched amount/paydate',(a.loc[a.execution_admitted,'execution_cash_events']==a.loc[a.execution_admitted,'execution_cash_matched_events']).all())
    check('all execution chains downloaded',a.loc[a.execution_admitted,'full_normalization_chain'].all())
    complex_events=e[(e.event_type=='splits')&(e.event_classification=='synthetic_or_complex_normalization_factor_not_quantity_split')].merge(a[a.execution_admitted][['source_symbol','execution_valid_from']],on='source_symbol')
    check('complex source factors never inside admitted execution interval',(complex_events.event_date<complex_events.execution_valid_from).all())
    quantities=e[(e.event_type=='splits')&(e.event_date<='2021-12-31')].merge(a[a.execution_admitted][['source_symbol','execution_valid_from']],on='source_symbol')
    inside=quantities[quantities.event_date>=quantities.execution_valid_from]
    check('every quantity event inside execution cohort primary verified',inside.quantity_event_primary_verified.astype(str).str.lower().eq('true').all())
    cash=e[e.cash_match.astype(str).str.lower().eq('true')]
    difference=(pd.to_numeric(cash.nominal_amount)-pd.to_numeric(cash.cash_amount_independent)).abs()
    check('matched cash amounts obey strict source precision tolerance',(difference<=pd.to_numeric(cash.cash_match_tolerance_usd)+1e-12).all())
    check('every matched cash amount has explicit USD',cash.cash_currency_independent.eq('USD').all())
    check('execution intervals have at least253 sessions',(a.loc[a.execution_admitted,'execution_rows']>=253).all())
    check('execution feature warmup starts inside admitted cohort',not x.loc[x.groupby('source_symbol').cumcount()<252,'execution_feature_eligible_253'].any())
    check('post2021 metadata contains only split normalization events',(e.loc[e.event_date>'2021-12-31','event_type']=='splits').all())
    check('no padded monthly observations',m.date.isin(sessions.groupby(sessions.session_date.str[:7]).session_date.last()).all())
    check('BHF pre regular-way history excluded',p.loc[p.source_symbol=='BHF','date'].min()>='2017-08-07')
    check('AAL predecessor pre2013 history excluded',p.loc[p.source_symbol=='AAL','date'].min()>='2013-12-09')
    check('DD predecessor chain excluded',p.loc[p.source_symbol=='DD','date'].min()>='2019-06-03')
    check('UA precise independent Low repair',np.isclose(p.loc[(p.source_symbol=='UA')&(p.date=='2021-05-05'),'low_provider'].iloc[0],20.57))
    apple=x[(x.source_symbol=='AAPL')&(x.date=='2020-08-07')]
    check('Apple nominal split reconstruction independent BVL anchor',len(apple)==1 and np.isclose(apple.close_nominal.iloc[0],444.45,atol=0.0051))
    bhf=x[(x.source_symbol=='BHF')&(x.date=='2017-08-07')]
    check('BHF independent Nasdaq nominal regular way anchor',len(bhf)==1 and np.isclose(bhf.close_nominal.iloc[0],61.72,atol=0.0051))
    check('CTRA and ADCT not admitted',not a.loc[a.source_symbol.isin(['CTRA','ADCT']),'analytical_admitted'].any())
    check('FB recovered through confirmed META lookup',(p.loc[p.source_symbol=='FB','provider_symbol']=='META').all())
    link=p[['source_symbol','security_id']].drop_duplicates().merge(identity[['source_symbol','security_id']],on='source_symbol',suffixes=('_panel','_master'))
    check('security keys synchronized with latest master',(link.security_id_panel==link.security_id_master).all())
    check('identity master frozen hash',manifest['identity_master_sha256']==sha(ROOT/'data/release_v1/identity/security_master.csv'))
    check('calendar frozen hash',manifest['calendar_sha256']==sha(ROOT/'data/release_v1/market_inputs/sessions.csv'))
    for name,entry in manifest['files'].items():check('file SHA '+name,sha(ROOT/entry['path'])==entry['sha256'])
    old=json.loads((ROOT/'data/first_research_us/price_inputs/manifest.json').read_text('utf8'))
    check('original input panel unchanged',sha(ROOT/'data/first_research_us/price_inputs/prices_daily.csv.gz')==old['panel_sha256'])
    check('all publishable data files <95MB',all((ROOT/v['path']).stat().st_size<95_000_000 for v in manifest['files'].values()))
    check('no model fits in release',manifest['counts']['models_trained']==0)
    output={'checks':checks,'passed':sum(x['passed'] for x in checks),'failed':sum(not x['passed'] for x in checks),'counts':manifest['counts']}
    (REP/'validation.json').write_text(json.dumps(output,indent=2)+'\n',encoding='utf8')
    print(json.dumps(output,indent=2))
    if output['failed']:raise SystemExit(1)
if __name__=='__main__':main()
