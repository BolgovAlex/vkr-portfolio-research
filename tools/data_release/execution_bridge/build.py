"""Read-only bridge of analytic feature keys to bounded execution cohorts. No labels/fits."""
from pathlib import Path
import json,hashlib
import numpy as np
import pandas as pd
import exchange_calendars as xc
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'data/release_v1/execution_bridge';REP=ROOT/'research/data_release_v1/execution_bridge'
KEYS=['security_id','source_symbol','signal_date']
TECH=['momentum_21','momentum_63','momentum_126','momentum_252','volatility_21_annualized','volatility_63_annualized','drawdown_252']
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def info(p):return {'path':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'bytes':p.stat().st_size}
def dump(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def main():
    OUT.mkdir(parents=True,exist_ok=True);REP.mkdir(parents=True,exist_ok=True)
    inputs=[ROOT/x for x in ['data/release_v1/integration/component_manifest.json','data/release_v1/integration/features.parquet','data/release_v1/prices/component_manifest.json','data/release_v1/prices/analytical_admitted_daily.parquet','data/release_v1/prices/admission.csv','data/release_v1/market_inputs/sessions.csv']]
    before=[info(p) for p in inputs]
    feature=pd.read_parquet(inputs[1]);daily=pd.read_parquet(inputs[3]);admission=pd.read_csv(inputs[4],keep_default_na=False);calendar=pd.read_csv(inputs[5])
    assert len(feature)==60891 and not feature.duplicated(KEYS).any()
    dates=calendar.session_date.tolist();monthends=set(calendar.loc[calendar.is_month_end,'session_date'])
    xcals=xc.get_calendar('XNYS');last_next=xcals.next_session(pd.Timestamp(dates[-1])).date().isoformat()
    next_session=dict(zip(dates,dates[1:]+[last_next]))
    endpoint=daily[daily.date.isin(monthends)][['security_id','source_symbol','date','execution_admitted','execution_feature_eligible_253','execution_cohort_id']].rename(columns={'date':'signal_date','execution_admitted':'exact_monthend_execution_admitted'})
    bridge=feature[KEYS].merge(endpoint,on=KEYS,how='left',validate='one_to_one',indicator=True)
    bridge['exact_monthend_price_observed']=bridge['_merge'].eq('both');bridge=bridge.drop(columns='_merge')
    for c in ['exact_monthend_execution_admitted','execution_feature_eligible_253']:bridge[c]=bridge[c].fillna(False).astype(bool)
    bridge['execution_cohort_id']=bridge.execution_cohort_id.fillna('')
    bridge=bridge.merge(admission[['security_id','source_symbol','execution_valid_from']],on=['security_id','source_symbol'],how='left',validate='many_to_one')
    bridge['execution_valid_from']=bridge.execution_valid_from.fillna('')
    bridge['execution_monthly_eligible_asof']=bridge.exact_monthend_price_observed&bridge.exact_monthend_execution_admitted&bridge.execution_feature_eligible_253
    bridge['next_actual_execution_session']=bridge.signal_date.map(next_session)
    bridge['next_session_within_quote_release']=bridge.next_actual_execution_session.le(dates[-1])
    def reason(r):
        if not r['exact_monthend_price_observed']:return 'missing_exact_monthend_analytic_price'
        if not r['execution_valid_from']:return 'no_admitted_execution_cohort'
        if not r['exact_monthend_execution_admitted']:return 'outside_independent_execution_cohort'
        if not r['execution_feature_eligible_253']:return 'fewer_than_253_observations_inside_execution_cohort'
        return ''
    bridge['ineligible_reason']=bridge.apply(reason,axis=1)
    bridge['cohort_entry_policy']='independent_empty_inventory; no carried positions or feature warmup across cut'
    bridge.to_parquet(OUT/'monthly_eligibility.parquet',index=False,compression='zstd')
    eligible=bridge[bridge.execution_monthly_eligible_asof]
    eligible.to_parquet(OUT/'eligible_monthly_keys.parquet',index=False,compression='zstd')
    bydate=bridge.groupby('signal_date').agg(analytic_feature_rows=('source_symbol','size'),exact_execution_endpoint_rows=('exact_monthend_execution_admitted','sum'),execution_warmup_253_rows=('execution_feature_eligible_253','sum'),execution_monthly_eligible_rows=('execution_monthly_eligible_asof','sum'),next_session_inside_quote_release_rows=('next_session_within_quote_release','sum')).reset_index()
    bydate.to_csv(OUT/'counts_by_date.csv',index=False)
    bridge[~bridge.execution_monthly_eligible_asof].groupby('ineligible_reason').size().rename('rows').to_csv(OUT/'ineligible_reason_counts.csv')
    # Recompute the seven existing market predictors solely inside execution suffixes.
    # On eligible keys every existing window lies entirely inside the same cohort.
    recomputed=[]
    for symbol,g in daily[daily.execution_admitted].groupby('source_symbol',sort=False):
        g=g.sort_values('date').copy();close=g.adjusted_close;ret=close.pct_change(fill_method=None)
        for n in [21,63,126,252]:g[f'momentum_{n}']=close/close.shift(n)-1
        for n in [21,63]:g[f'volatility_{n}_annualized']=ret.rolling(n,min_periods=n).std(ddof=1)*np.sqrt(252)
        g['drawdown_252']=close/close.rolling(252,min_periods=252).max()-1
        recomputed.append(g[g.date.isin(monthends)][['security_id','source_symbol','date']+TECH].rename(columns={'date':'signal_date'}))
    rec=pd.concat(recomputed,ignore_index=True)
    compare=feature.merge(eligible[KEYS],on=KEYS,validate='one_to_one').merge(rec,on=KEYS,suffixes=('_original','_execution'),validate='one_to_one')
    feature_comparison=[]
    for c in TECH:
        aa=compare[c+'_original'];bb=compare[c+'_execution'];ok=np.isclose(aa,bb,rtol=1e-10,atol=1e-12,equal_nan=True)
        feature_comparison.append({'field':c,'compared_rows':len(compare),'mismatches':int((~ok).sum()),'max_abs_difference':float((aa-bb).abs().max())})
    checks=[]
    def ck(name,ok):checks.append({'check':name,'passed':bool(ok)})
    ck('all60891analyticfeaturekeysretained',len(bridge)==len(feature) and bridge[KEYS].equals(feature[KEYS]))
    ck('bridgekeysunique',not bridge.duplicated(KEYS).any())
    ck('exactcalendarends',bridge.signal_date.isin(monthends).all())
    ck('strictnextsessionforallsignals',bridge.next_actual_execution_session.notna().all() and (bridge.next_actual_execution_session>bridge.signal_date).all())
    ck('nextsessionsinsidecalendarorverifiedextension',bridge.next_actual_execution_session.isin(set(dates)|{last_next}).all())
    ck('eligibilityexactconjunction',bridge.execution_monthly_eligible_asof.eq(bridge.exact_monthend_price_observed&bridge.exact_monthend_execution_admitted&bridge.execution_feature_eligible_253).all())
    ck('allineligiblesexplained',bridge.ineligible_reason.ne('').eq(~bridge.execution_monthly_eligible_asof).all())
    ck('nocohortborrowbeforecut',(eligible.signal_date>=eligible.execution_valid_from).all() and eligible.execution_cohort_id.ne('').all())
    ck('allselectedkeysrecomputed',len(compare)==len(eligible))
    ck('originalmarketfeaturesunchanged',all(x['mismatches']==0 for x in feature_comparison))
    ck('lastmonthretainedwithoutfuturequotes',len(bridge[bridge.signal_date==dates[-1]])==len(feature[feature.signal_date==dates[-1]]) and bridge.loc[bridge.signal_date==dates[-1],'next_actual_execution_session'].eq(last_next).all())
    ck('readonlyinputsunchanged',all(sha(p)==x['sha256'] for p,x in zip(inputs,before)))
    ck('no433symbolsassumption',eligible.source_symbol.nunique()<=433 and len(eligible)<len(feature))
    counts={'all_analytic_feature_keys':len(bridge),'execution_monthly_eligible_rows':len(eligible),'execution_monthly_eligible_symbols':int(eligible.source_symbol.nunique()),'ineligible_rows':int((~bridge.execution_monthly_eligible_asof).sum()),'last_month_analytic_rows':int((bridge.signal_date==dates[-1]).sum()),'last_month_execution_eligible_rows':int(((bridge.signal_date==dates[-1])&bridge.execution_monthly_eligible_asof).sum()),'labels_read':0,'models_fitted':0}
    validation={'counts':counts,'passed':sum(x['passed'] for x in checks),'failed':sum(not x['passed'] for x in checks),'checks':checks,'feature_comparison':feature_comparison}
    dump(REP/'validation.json',validation)
    manifest={'component':'execution_bridge','version':'release_v1','status':'PASS' if not validation['failed'] else 'FAIL','counts':counts,'inputs':before,'outputs':[info(p) for p in sorted(OUT.iterdir()) if p.is_file() and p.name!='component_manifest.json'],'build_script':info(Path(__file__)),'validation':info(REP/'validation.json'),'schema':{c:str(bridge[c].dtype) for c in bridge.columns},'contract':{'feature_values':'Unchanged integration/features.parquet; bridge is eligibility/keys only. All seven market predictors verified by recomputation inside execution cohorts on eligible keys.','eligibility':'exact monthend execution admission AND253observations inside that execution cohort; analytic feature eligibility already required by the key set','cohort_transition':'Independent cohort begins with empty positions. No seamless carried-position exit/reentry through a cut or borrowed price warmup.','next_session':'Strictly next XNYS4.13.3 session; final2021-12-31 signal maps to2022-01-03 from calendar only, no future quotes. Calendar session is not a filled trade.','no_future_filter':'No labels read or filtered; final month and unavailable next quotes remain in all-key and eligible-key outputs.','secondary_gates':'Historical universe publication-asof, first-vintage fundamental limits and execution-data qualifications remain in the original component contracts.'}}
    manifest['verification_script']=info(Path(__file__).with_name('verify.py'))
    manifest['all_bridge_fields_are_diagnostics_or_keys_not_predictors']=True
    dump(OUT/'component_manifest.json',manifest)
    if validation['failed']:raise RuntimeError([x for x in checks if not x['passed']])
    print(json.dumps({'counts':counts,'checks_passed':validation['passed'],'failed':validation['failed']},indent=2))
if __name__=='__main__':main()
