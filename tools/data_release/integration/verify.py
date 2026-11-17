"""Independent data-only review of saved monthly outputs and source rows."""
from pathlib import Path
import json,hashlib,argparse
from datetime import datetime,timezone
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3];DATA=ROOT/'data/release_v1/integration';REP=ROOT/'research/data_release_v1/integration'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main(draft=False):
    manifest=json.loads((DATA/'component_manifest.json').read_text(encoding='utf8'))
    contract=json.loads((REP/'field_contract.json').read_text(encoding='utf8'))
    checks=[]
    def check(name,value,detail=None):checks.append({'check':name,'passed':bool(value),'detail':detail})
    for entry in manifest['inputs']+manifest['outputs']:check('hash:'+entry['path'],sha(ROOT/entry['path'])==entry['sha256'])
    for entry in manifest['component_manifests']:check('component_manifest_hash:'+entry['path'],sha(ROOT/entry['path'])==entry['sha256'])
    keys=['security_id','source_symbol','signal_date']
    f=pd.read_parquet(DATA/'features.parquet');l=pd.read_parquet(DATA/'labels.parquet');e=pd.read_parquet(DATA/'eligibility_diagnostics.parquet');ld=pd.read_parquet(DATA/'label_diagnostics.parquet')
    sessions=pd.read_csv(ROOT/'data/release_v1/market_inputs/sessions.csv');calendar=sessions.session_date.tolist();ordinal={d:i for i,d in enumerate(calendar)}
    ends=sessions.groupby(sessions.session_date.str[:7]).session_date.max().tolist();endnext=dict(zip(ends,ends[1:]+[None]))
    prices=pd.read_parquet(ROOT/'data/release_v1/prices/analytical_admitted_daily.parquet')
    link=pd.read_csv(ROOT/'data/release_v1/identity/issuer_links.csv',keep_default_na=False,dtype={'issuer_cik':str})
    master=pd.read_csv(ROOT/'data/release_v1/identity/security_master.csv',keep_default_na=False)
    group={s:g.sort_values('date').reset_index(drop=True) for s,g in prices.groupby('source_symbol')}
    linkgroups={s:g.to_dict('records') for s,g in link.groupby('source_symbol')}
    check('all_candidate_cells_640_times_180',len(e)==640*180 and not e.duplicated(keys).any())
    check('all_dates_are_exact_calendar_monthends',set(e.signal_date)==set(ends) and set(f.signal_date)<=set(ends))
    signal_times=pd.read_csv(ROOT/'data/release_v1/market_inputs/monthly_signals.csv').set_index('session_date').monthly_signal_at_utc.to_dict()
    endpoint_times=f[keys].merge(prices[['source_symbol','date','daily_bar_available_at_utc']],left_on=['source_symbol','signal_date'],right_on=['source_symbol','date'],validate='one_to_one')
    check('all_current_bars_available_before_monthly_signal',pd.to_datetime(endpoint_times.daily_bar_available_at_utc,utc=True).lt(pd.to_datetime(endpoint_times.signal_date.map(signal_times),utc=True)).all())
    check('predictors_exact_explicit_allowlist',f.columns.tolist()==keys+contract['predictor_allowlist'])
    check('features_no_target_or_diagnostic_fields',not any(any(t in c for t in ['label','reason','eligible','mask','source_filed','absence','available','benchmark','rf_']) for c in f.columns if c not in keys))
    check('feature_and_label_keysets_identical',set(map(tuple,f[keys].values))==set(map(tuple,l[keys].values)) and not f.duplicated(keys).any() and not l.duplicated(keys).any())
    expected=e.identity_eligible_asof&e.universe_candidate_asof&e.exact_admitted_price_asof&e.warmup_253_asof
    check('eligibility_uses_only_contemporaneous_admission',np.array_equal(expected,e.eligible_asof))
    universe=pd.read_csv(DATA/'historical_universe_source.csv',keep_default_na=False)
    actual_membership={}
    for s,g in universe.groupby('ticker'):
        for d in ends:actual_membership[(s,d)]=any(r.start_date<=d<(r.end_date or '9999-12-31') for r in g.itertuples())
    check('every_membership_flag_matches_interval_source',all(r.universe_candidate_asof==actual_membership.get((r.source_symbol,r.signal_date),False) for r in e.itertuples()))
    identity_master=master.set_index('source_symbol').identity_admitted.to_dict()
    check('every_identity_flag_matches_frozen_dated_links',all(r.identity_eligible_asof==bool(identity_master[r.source_symbol] and any(q['identity_admitted'] and q['valid_from']<=r.signal_date<q['valid_to_exclusive'] for q in linkgroups[r.source_symbol])) for r in e.itertuples()))
    check('feature_keys_equal_eligibility_without_future_filter',set(map(tuple,f[keys].values))==set(map(tuple,e.loc[expected,keys].values)))
    check('missing_future_outcomes_retained',len(l.loc[~l.label_observed])>0 and l.loc[~l.label_observed,'next_month_return_adjusted'].isna().all())
    check('latest_month_all_eligible_features_retained',f.signal_date.eq(ends[-1]).sum()==e.loc[e.signal_date.eq(ends[-1]),'eligible_asof'].sum() and f.signal_date.eq(ends[-1]).sum()>0)
    check('latest_month_targets_right_censored',l.loc[l.signal_date.eq(ends[-1]),'next_month_return_adjusted'].isna().all() and l.loc[l.signal_date.eq(ends[-1]),'label_missing_reason'].eq('right_censored_at_release_end').all())
    observed=l.loc[l.label_observed].copy()
    check('no_target_date_after_2021',observed.label_end_date.le('2021-12-31').all())
    check('next_endpoint_is_consecutive_calendar_month',all(r.label_end_date==endnext[r.signal_date] for r in observed.itertuples()))
    check('observed_label_available_after_signal',pd.to_datetime(observed.label_available_at_utc,utc=True).gt(pd.to_datetime(observed.signal_date,utc=True)).all())
    warmup_ok=[];sampled_feature_errors=[];feature_checks=0
    sampled=f.sample(n=min(2500,len(f)),random_state=20261117)
    sample_keys=set(map(tuple,sampled[['source_symbol','signal_date']].values))
    for s,feature_group in f.groupby('source_symbol'):
        p=group[s];loc={d:i for i,d in enumerate(p.date)};raw=p.adjusted_close.to_numpy(float);ords=np.array([ordinal[d] for d in p.date])
        for row in feature_group.to_dict('records'):
            d=row['signal_date'];i=loc[d];start=i-252;window_dates=p.date.iloc[start:i+1].tolist()
            active=[q for q in linkgroups[s] if q['identity_admitted'] and q['valid_from']<=d<q['valid_to_exclusive']]
            valid=len(window_dates)==253 and len(active)==1 and window_dates[0]>=active[0]['valid_from'] and (np.diff(ords[start:i+1])==1).all()
            warmup_ok.append(valid)
            if (s,d) in sample_keys:
                calculated={f'momentum_{n}':raw[i]/raw[i-n]-1 for n in [21,63,126,252]}
                for n in [21,63]:calculated[f'volatility_{n}_annualized']=np.std(raw[i-n+1:i+1]/raw[i-n:i]-1,ddof=1)*np.sqrt(252)
                calculated['drawdown_252']=raw[i]/max(raw[i-251:i+1])-1
                feature_checks+=len(calculated)
                if not all(np.isclose(row[k],v,rtol=1e-11,atol=1e-12) for k,v in calculated.items()):sampled_feature_errors.append((s,d))
    check('all_feature_windows_have253consecutive_sessions_in_same_issuer_link',all(warmup_ok),len(warmup_ok))
    check('independent_market_feature_recalculation_sample',not sampled_feature_errors,{'numeric_checks':feature_checks,'errors':sampled_feature_errors[:10]})
    label_errors=[];label_path_errors=[];membership_exits_retained=0
    member_lookup=e.set_index(['source_symbol','signal_date']).universe_candidate_asof.to_dict()
    price_indices={s:g.set_index('date') for s,g in group.items()}
    for r in observed.itertuples():
        p=price_indices[r.source_symbol];a=float(p.loc[r.signal_date,'adjusted_close']);b=float(p.loc[r.label_end_date,'adjusted_close'])
        if not np.isclose(r.next_month_return_adjusted,b/a-1,rtol=1e-12,atol=1e-12):label_errors.append((r.source_symbol,r.signal_date))
        path=p.loc[r.signal_date:r.label_end_date].index.tolist()
        expected_path=calendar[ordinal[r.signal_date]:ordinal[r.label_end_date]+1]
        same_issuer_link=any(q['identity_admitted'] and q['valid_from']<=r.signal_date and r.label_end_date<q['valid_to_exclusive'] for q in linkgroups[r.source_symbol])
        if path!=expected_path or not same_issuer_link:label_path_errors.append((r.source_symbol,r.signal_date))
        if not member_lookup[(r.source_symbol,r.label_end_date)]:membership_exits_retained+=1
    check('all_observed_targets_equal_saved_endpoint_ratios',not label_errors,len(observed))
    check('all_observed_labels_same_issuer_link_and_complete_consecutive_daily_path',not label_path_errors,len(observed))
    check('future_membership_not_used_to_remove_exit_labels',membership_exits_retained>0,membership_exits_retained)
    # Verify every used fundamental value against the separate dated evidence.
    fund_path=ROOT/contract['fundamental_diagnostics'];fund=pd.read_parquet(fund_path)
    chosen=f[keys].merge(fund,on=keys,how='left',validate='one_to_many')
    seen=chosen.loc[chosen.value.notna()]
    check('fundamental_diagnostics_are_separate_from_predictors',len(chosen)==len(f)*9 and not any(c in f.columns for c in ['absence_type','status','version_id','reporting_age_days','research_mask_allowed']))
    check('all_used_fundamentals_filed_before_signal',seen.source_filed.lt(seen.signal_date).all() and seen.available_date.le(seen.signal_date).all())
    check('all_used_fundamentals_reporting_age<=550',seen.reporting_age_days.le(550).all())
    check('all_used_fundamentals_identity_eligible',seen.identity_eligible_asof.all())
    wide=chosen.pivot(index=keys,columns='feature',values='value').reset_index()
    joined=f.merge(wide,on=keys,suffixes=('_feature','_evidence'),validate='one_to_one')
    fund_fields=[x for x in contract['predictor_allowlist'] if x in set(fund.feature)]
    check('all_fundamental_numeric_values_and_NAs_match_evidence',all(np.allclose(joined[x+'_feature'],joined[x+'_evidence'],equal_nan=True,rtol=0,atol=0) for x in fund_fields))
    check('nullable_features_no_infinite_values',not np.isinf(f[contract['predictor_allowlist']].to_numpy(float)).any())
    check('models_fitted_is_zero',manifest['models_fitted']==0 and contract['models_fitted']==0)
    check('PIT_not_claimed',not e.universe_publication_asof_verified.any() and 'neither' in contract['scope'])
    if not draft:
        pm=json.loads((ROOT/'data/release_v1/prices/component_manifest.json').read_text(encoding='utf8'));fm=json.loads((ROOT/'data/release_v1/fundamentals/component_manifest.json').read_text(encoding='utf8'))
        check('prices_identity_freeze_synchronized',pm['identity_master_sha256']==sha(ROOT/'data/release_v1/identity/security_master.csv'))
        check('prices_calendar_version_synchronized',pm['calendar_sha256']==sha(ROOT/'data/release_v1/market_inputs/sessions.csv'))
        check('fundamentals_identity_and_links_synchronized',fm['identity_master_sha256']==sha(ROOT/'data/release_v1/identity/security_master.csv') and fm['issuer_links_sha256']==sha(ROOT/'data/release_v1/identity/issuer_links.csv'))
    report={'status':'PASS' if all(x['passed'] for x in checks) else 'FAIL','draft':draft,'checks':checks,'check_count':len(checks),'failed_checks':sum(not x['passed'] for x in checks),'models_fitted':0,'review_scope':'Independent source-row/calendar/window/label/fundamental checks; not a market-completeness or first-vintage certificate','verified_utc':datetime.now(timezone.utc).isoformat()}
    (REP/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k!='checks'}))
    if report['failed_checks']:raise SystemExit(1)
    if not draft:
        summary=json.loads((REP/'summary.json').read_text(encoding='utf8'));summary['status']='PASS';summary['independent_check_count']=len(checks)
        (REP/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        manifest['counts']=summary
        manifest['status']='PASS';manifest['independent_verification']={'path':'research/data_release_v1/integration/verification.json','sha256':sha(REP/'verification.json'),'checks':len(checks)}
        (DATA/'component_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--draft',action='store_true');args=parser.parse_args();main(args.draft)
