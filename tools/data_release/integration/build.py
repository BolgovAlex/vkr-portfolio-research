"""Join data components without fitting or selecting on future outcomes."""
from pathlib import Path
import csv,json,hashlib,shutil,argparse
from datetime import datetime,timezone
from collections import defaultdict,Counter
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
DATA=ROOT/'data/release_v1/integration';REP=ROOT/'research/data_release_v1/integration'
PRICE=ROOT/'data/release_v1/prices';FUND=ROOT/'data/release_v1/fundamentals/issuer_layer_v5'
MARKET=ROOT/'data/release_v1/market_inputs';IDENTITY=ROOT/'data/release_v1/identity'
KEYS=['security_id','source_symbol','signal_date']
MARKET_FEATURES=['momentum_21','momentum_63','momentum_126','momentum_252','volatility_21_annualized','volatility_63_annualized','drawdown_252']
FUND_FEATURES=['equity_parent_to_assets','net_income_parent_to_assets_end','operating_cashflow_total_to_assets_end','cash_to_assets','liabilities_to_assets','equity_total_including_nci_to_assets','profit_consolidated_to_assets_end','asset_growth_same_filing','assets_reference_age_days']

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,value):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf8')
def fileinfo(p):return {'path':p.relative_to(ROOT).as_posix(),'sha256':digest(p),'bytes':p.stat().st_size}

def main(draft=False):
    DATA.mkdir(parents=True,exist_ok=True);REP.mkdir(parents=True,exist_ok=True)
    freeze=json.loads((ROOT/'research/data_release_v1/identity/identity_release_freeze.json').read_text(encoding='utf8'))
    for name,expected in freeze['files'].items():assert digest(ROOT/name)==expected,('identity freeze changed',name)
    master=pd.read_csv(IDENTITY/'security_master.csv',keep_default_na=False,dtype={'issuer_cik':str})
    links=pd.read_csv(IDENTITY/'issuer_links.csv',keep_default_na=False,dtype={'issuer_cik':str})
    sessions=pd.read_csv(MARKET/'sessions.csv');dates=sessions['session_date'].tolist();positions={d:i for i,d in enumerate(dates)}
    signals=pd.read_csv(MARKET/'monthly_signals.csv').rename(columns={'session_date':'signal_date','monthly_signal_at_utc':'signal_at_utc'})
    assert len(signals)==180 and signals['signal_date'].is_unique
    assert sessions.groupby(sessions.session_date.str[:7]).session_date.max().tolist()==signals['signal_date'].tolist()
    source_registry=ROOT/'.research_work/sp500_intervals_received.csv'
    portable_registry=DATA/'historical_universe_source.csv'
    if source_registry.exists():
        if portable_registry.exists():assert digest(source_registry)==digest(portable_registry),'historical universe version changed'
        else:shutil.copyfile(source_registry,portable_registry)
    universe=pd.read_csv(portable_registry,keep_default_na=False)
    member=defaultdict(list)
    for r in universe.to_dict('records'):member[r['ticker']].append((r['start_date'],r['end_date'] or '9999-12-31'))
    link_groups={s:g.to_dict('records') for s,g in links.groupby('source_symbol')}
    bysymbol=master.set_index('source_symbol').to_dict('index')
    daily=pd.read_parquet(PRICE/'analytical_admitted_daily.parquet')
    assert daily['analytical_admitted'].all() and not daily.duplicated(['source_symbol','date']).any()
    daily=daily.sort_values(['source_symbol','date']).reset_index(drop=True)
    feature_records=[];endpoint_lookup={};history_diagnostics=[]
    signal_dates=set(signals.signal_date)
    for symbol,g in daily.groupby('source_symbol',sort=False):
        m=bysymbol[symbol];g=g.copy().sort_values('date').reset_index(drop=True)
        assert g.security_id.eq(m['security_id']).all(),symbol
        g['session_position']=g.date.map(positions)
        assert g.session_position.notna().all(),symbol
        issuer_segment=[]
        for d in g.date:
            active=[l for l in link_groups.get(symbol,[]) if l['identity_admitted'] and l['valid_from']<=d<l['valid_to_exclusive']]
            assert len(active)==1,(symbol,d,active)
            l=active[0];issuer_segment.append(l['issuer_cik']+'@'+l['valid_from'])
        g['issuer_segment']=issuer_segment
        new_segment=g.session_position.diff().ne(1)|g.issuer_segment.ne(g.issuer_segment.shift())
        g['segment_number']=new_segment.cumsum().astype(int)
        g['segment_key']=symbol+'@'+g.segment_number.astype(str)
        g['consecutive_bars']=g.groupby('segment_number').cumcount()+1
        for seg,part in g.groupby('segment_number',sort=False):
            idx=part.index;adjusted=part.adjusted_close.astype(float)
            assert np.isfinite(adjusted).all() and (adjusted>0).all()
            ret=adjusted.pct_change(fill_method=None)
            for n in [21,63,126,252]:g.loc[idx,f'momentum_{n}']=adjusted/adjusted.shift(n)-1
            for n in [21,63]:g.loc[idx,f'volatility_{n}_annualized']=ret.rolling(n,min_periods=n).std(ddof=1)*np.sqrt(252)
            g.loc[idx,'drawdown_252']=adjusted/adjusted.rolling(252,min_periods=252).max()-1
        for row in g.loc[g.date.isin(signal_dates)].to_dict('records'):
            endpoint_lookup[(symbol,row['date'])]=row
            feature_records.append({**{k:row[k] for k in ['security_id','source_symbol']},'signal_date':row['date'],**{k:float(row[k]) for k in MARKET_FEATURES}})
        history_diagnostics.append({'source_symbol':symbol,'security_id':m['security_id'],'daily_rows':len(g),'segments':int(g.segment_number.max()),'first_date':g.date.iloc[0],'last_date':g.date.iloc[-1]})
    pd.DataFrame(history_diagnostics).to_csv(REP/'history_segments_by_symbol.csv',index=False)
    # Eligibility is built using only fields known at t. No future endpoint,
    # completed label, future member flag or future fundamental is consulted.
    grid=[]
    for s,m in bysymbol.items():
        for signal in signals.to_dict('records'):
            d=signal['signal_date'];active=[l for l in link_groups.get(s,[]) if l['identity_admitted'] and l['valid_from']<=d<l['valid_to_exclusive']]
            identity=bool(m['identity_admitted'] and len(active)==1)
            membership=any(lo<=d<hi for lo,hi in member[s])
            price=endpoint_lookup.get((s,d));has_price=price is not None
            warmup=has_price and price['consecutive_bars']>=253
            reasons=[]
            if not identity:reasons.append('identity_quarantine_or_outside_interval')
            if not membership:reasons.append('outside_received_historical_membership')
            if not has_price:reasons.append('no_admitted_price_on_exact_signal_session')
            elif not warmup:reasons.append('fewer_than_253_consecutive_bars_inside_lineage_segment')
            grid.append({'security_id':m['security_id'],'source_symbol':s,'signal_date':d,'month':signal['month'],'signal_at_utc':signal['signal_at_utc'],
                         'identity_eligible_asof':identity,'universe_candidate_asof':membership,'exact_admitted_price_asof':has_price,'warmup_253_asof':bool(warmup),
                         'consecutive_bars_asof':int(price['consecutive_bars']) if has_price else 0,'segment_key_asof':price['segment_key'] if has_price else '',
                         'eligible_asof':bool(identity and membership and has_price and warmup),'eligibility_missing_reasons':';'.join(reasons),
                         'universe_publication_asof_verified':False})
    eligibility=pd.DataFrame(grid)
    eligibility.to_parquet(DATA/'eligibility_diagnostics.parquet',index=False)
    market_features=pd.DataFrame(feature_records)
    fundamental=pd.read_parquet(FUND/'security_numeric_view.parquet')
    assert not fundamental.duplicated(KEYS).any() and len(fundamental)==640*180
    features=eligibility.loc[eligibility.eligible_asof,KEYS].merge(market_features,on=KEYS,how='left',validate='one_to_one').merge(fundamental[KEYS+FUND_FEATURES],on=KEYS,how='left',validate='one_to_one')
    assert features[MARKET_FEATURES].notna().all().all()
    features.to_parquet(DATA/'features.parquet',index=False)
    # Label construction is intentionally after the eligibility and feature
    # output. A missing future endpoint remains missing, never a zero return.
    next_date={d:(signals.signal_date.iloc[i+1] if i+1<len(signals) else None) for i,d in enumerate(signals.signal_date)}
    cash=pd.read_csv(MARKET/'cash_monthly.csv').set_index('month').cash_return_fraction.to_dict()
    benchmark=pd.read_csv(MARKET/'benchmark_monthly_labels.csv').set_index('session_date').next_month_total_return_proxy.to_dict()
    availability=sessions.set_index('session_date').daily_bar_available_at_utc.to_dict()
    labels=[]
    for row in eligibility.to_dict('records'):
        s=row['source_symbol'];d=row['signal_date'];end=next_date[d];a=endpoint_lookup.get((s,d));b=endpoint_lookup.get((s,end)) if end else None
        reason='observed'
        if end is None:reason='right_censored_at_release_end'
        elif a is None:reason='signal_endpoint_not_admitted'
        elif b is None:reason='next_consecutive_calendar_endpoint_missing'
        elif a['segment_key']!=b['segment_key']:reason='lineage_or_daily_calendar_gap_before_next_endpoint'
        observed=reason=='observed';target=float(b['adjusted_close']/a['adjusted_close']-1) if observed else np.nan
        realized_cash=cash.get(end[:7],np.nan) if end else np.nan
        labels.append({**{k:row[k] for k in KEYS},'label_end_date':end,'label_available_at_utc':availability.get(end),'next_month_return_adjusted':target,
                       'next_month_excess_return_adjusted':target-realized_cash if observed else np.nan,'realized_rf_next_month':realized_cash,
                       'realized_benchmark_next_month':benchmark.get(d,np.nan),'label_observed':observed,'label_missing_reason':reason,
                       'origin_eligible_asof':row['eligible_asof']})
    label_diagnostics=pd.DataFrame(labels)
    label_diagnostics.to_parquet(DATA/'label_diagnostics.parquet',index=False)
    selected_labels=features[KEYS].merge(label_diagnostics,on=KEYS,how='left',validate='one_to_one')
    selected_labels.to_parquet(DATA/'labels.parquet',index=False)
    coverage=eligibility.groupby('signal_date').agg(candidate_members=('universe_candidate_asof','sum'),identity_eligible=('identity_eligible_asof','sum'),admitted_exact_prices=('exact_admitted_price_asof','sum'),eligible_rows=('eligible_asof','sum')).reset_index()
    expected_counts={};uncovered=[]
    diagnostics_lookup={(r['source_symbol'],r['signal_date']):r for r in grid}
    for d in signals.signal_date:
        expected={s for s,intervals in member.items() if any(lo<=d<hi for lo,hi in intervals)}
        expected_counts[d]=len(expected)
        for s in sorted(expected):
            diagnostic=diagnostics_lookup.get((s,d))
            if diagnostic is None:uncovered.append({'source_symbol':s,'signal_date':d,'missing_reason':'historical_member_has_no_candidate_series_in_release'})
            elif not diagnostic['eligible_asof']:uncovered.append({'source_symbol':s,'signal_date':d,'missing_reason':diagnostic['eligibility_missing_reasons']})
    coverage['universe_expected_total']=coverage.signal_date.map(expected_counts)
    coverage['eligible_fraction_of_received_historical_universe']=coverage.eligible_rows/coverage.universe_expected_total
    pd.DataFrame(uncovered).to_csv(REP/'uncovered_historical_membership_cells.csv.gz',index=False,compression='gzip')
    observed_counts=selected_labels.groupby('signal_date').label_observed.sum()
    coverage['eligible_with_observed_next_label']=coverage.signal_date.map(observed_counts).fillna(0).astype(int)
    coverage.to_csv(REP/'coverage_by_signal.csv',index=False)
    missing=eligibility.loc[~eligibility.eligible_asof,['source_symbol','signal_date','eligibility_missing_reasons']].copy()
    missing['reason']=missing.eligibility_missing_reasons.str.split(';');missing=missing.explode('reason').drop(columns='eligibility_missing_reasons')
    missing.groupby(['signal_date','reason']).size().reset_index(name='count').to_csv(REP/'eligibility_missing_counts_by_signal.csv',index=False)
    selected_labels.groupby(['signal_date','label_missing_reason']).size().reset_index(name='count').to_csv(REP/'label_status_counts_by_signal.csv',index=False)
    fcoverage=features.groupby('signal_date')[FUND_FEATURES].agg(lambda v:int(v.notna().sum())).reset_index()
    fcoverage.to_csv(REP/'fundamental_observed_values_by_signal.csv',index=False)
    contract={'version':'integration_v1','models_fitted':0,'period':['2007-01-01','2021-12-31'],'keys':KEYS,'predictor_allowlist':MARKET_FEATURES+FUND_FEATURES,
              'forbidden_predictors':['label fields','realized_rf_next_month','realized_benchmark_next_month','eligibility flags/reasons','source paths/hashes','absence_type','research_mask_allowed','source_first_vintage_proven','currentSIC'],
              'eligibility':'identity interval AND received membership candidate AND exact admitted endpoint AND253 consecutive calendar bars inside issuer/price segment; no future-label filter; fundamental absence does not exclude',
              'label':'next consecutive calendar month-end adjusted-close ratio; same uninterrupted issuer/price segment; no membership-at-end filter; missing never zero',
              'features':'After close only;252lookback requires253consecutive prices; volatility sample std of simple daily returns,annualizedsqrt252; drawdown close/rolling252close maximum-1',
              'scope':'Restricted free-source candidate universe; current-source conditional identity, neither market-complete nor first-vintage/PIT certified',
              'execution':'This analytical view does not authorize portfolio execution; nominal prices/cashflows remain in separate prices component',
              'fundamental_missingness':'Preserved nullable numeric values; no automatic imputation or missing masks. Detailed reasons stay in fundamental diagnostic table, not predictors.',
              'fundamental_diagnostics':(FUND/'security_monthly_values_and_reasons.parquet').relative_to(ROOT).as_posix(),
              'timestamp_convention':'Uses market_inputs signal/bar timestamps; post-close research availability, not exact original vendor publication timestamp'}
    dump(REP/'field_contract.json',contract)
    summary={'status':'draft_pending_stable_component_manifests' if draft else 'built_no_fit_pending_independent_QA','source_symbols':len(master),'monthly_signals':len(signals),'all_candidate_cells':len(eligibility),'admitted_feature_rows':len(features),
             'admitted_symbols':features.source_symbol.nunique(),'observed_next_labels':int(selected_labels.label_observed.sum()),'eligible_rows_with_missing_future_label':int((~selected_labels.label_observed).sum()),
             'eligible_rows_latest_month':int(features.signal_date.eq(signals.signal_date.iloc[-1]).sum()),'feature_count':len(MARKET_FEATURES+FUND_FEATURES),'fundamental_nullable_values':int(features[FUND_FEATURES].isna().sum().sum()),
             'label_missing_counts':{str(k):int(v) for k,v in selected_labels.label_missing_reason.value_counts().items()},'eligible_monthly_min_after_warmup':int(coverage.loc[coverage.signal_date>='2008-01-01','eligible_rows'].min()),
             'eligible_monthly_max':int(coverage.eligible_rows.max()),'price_segments':sum(x['segments'] for x in history_diagnostics),'models_fitted':0}
    dump(REP/'summary.json',summary)
    input_paths=[IDENTITY/'security_master.csv',IDENTITY/'issuer_links.csv',PRICE/'analytical_admitted_daily.parquet',PRICE/'admission.csv',FUND/'security_numeric_view.parquet',FUND/'security_monthly_values_and_reasons.parquet',
                 MARKET/'sessions.csv',MARKET/'monthly_signals.csv',MARKET/'cash_monthly.csv',MARKET/'benchmark_monthly_labels.csv',portable_registry,Path(__file__).resolve()]
    input_paths.extend(p for p in [Path(__file__).with_name('verify.py'),Path(__file__).with_name('load_data.py'),REP/'README.md'] if p.exists())
    component_paths=[PRICE/'component_manifest.json',ROOT/'data/release_v1/fundamentals/component_manifest.json']
    if not draft:
        assert all(p.exists() for p in component_paths),'component manifest missing'
        price_manifest=json.loads(component_paths[0].read_text(encoding='utf8'))
        assert price_manifest['identity_master_sha256']==digest(IDENTITY/'security_master.csv'),'price identity version stale'
        assert price_manifest['calendar_sha256']==digest(MARKET/'sessions.csv'),'price calendar version stale'
        assert price_manifest['files']['analytical_admitted_daily.parquet']['sha256']==digest(PRICE/'analytical_admitted_daily.parquet'),'price analytical hash stale'
        fund_manifest=json.loads(component_paths[1].read_text(encoding='utf8'))
        assert fund_manifest['status']=='PASS','fundamental component not validated'
        assert fund_manifest['identity_master_sha256']==digest(IDENTITY/'security_master.csv') and fund_manifest['issuer_links_sha256']==digest(IDENTITY/'issuer_links.csv'),'fundamental identity version stale'
    manifest={'component':'integration','version':'release_v1','created_utc':datetime.now(timezone.utc).isoformat(),'status':summary['status'],'counts':summary,'inputs':[fileinfo(p) for p in input_paths],
              'component_manifests':[fileinfo(p) for p in component_paths if p.exists()],'pointers':{'features':(DATA/'features.parquet').relative_to(ROOT).as_posix(),'labels':(DATA/'labels.parquet').relative_to(ROOT).as_posix(),'eligibility_diagnostics':(DATA/'eligibility_diagnostics.parquet').relative_to(ROOT).as_posix(),'label_diagnostics':(DATA/'label_diagnostics.parquet').relative_to(ROOT).as_posix(),'fundamental_diagnostics':contract['fundamental_diagnostics']},
              'outputs':[fileinfo(p) for p in sorted(DATA.glob('*.parquet'))]+[fileinfo(p) for p in sorted(REP.glob('*.csv'))]+[fileinfo(p) for p in sorted(REP.glob('*.csv.gz'))]+[fileinfo(REP/'field_contract.json')],'models_fitted':0}
    dump(DATA/'component_manifest.json',manifest)
    print(json.dumps(summary))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--draft',action='store_true');args=parser.parse_args();main(args.draft)
