"""Bound historical candidates by dated membership; audit, never fit/select models."""
from pathlib import Path
from datetime import datetime, timezone
import json, hashlib
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/data_bottlenecks_20261117'
DATA=ROOT/'data/iterations/data_bottlenecks_20261117'
INPUTS={
 'registry':'.research_work/sp500_intervals_received.csv',
 'pilot':'data/first_research_us/price_inputs/prices_daily.csv.gz',
 'recovered':'research/iterations/data_identity_20261117/additional_historical_prices.csv.gz',
 'aliases':'research/iterations/data_identity_20261117/named_identity_cases.json',
 'old_panel':'research/first_research/runs/forecast_pilot_20261117_r2_01/prepared_panel.csv.gz',
 'missing_labels':'research/iterations/data_identity_20261117/missing_label_cases.csv',
 'corporate_actions':'data/pilot_us_stocks/corporate_actions.jsonl',
}
HARD={'CTRA','FB'}


def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as stream:
  for block in iter(lambda:stream.read(1048576),b''):h.update(block)
 return h.hexdigest()


def dump(path,d):path.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')


def main():
 assert not (OUT/'summary.json').exists(),'Preserve previous completed study'
 OUT.mkdir(parents=True,exist_ok=True);DATA.mkdir(parents=True,exist_ok=True)
 hashes={p:sha(ROOT/p) for p in INPUTS.values()}
 dump(OUT/'study_config.json',{'scope':'Data-quality and dated-membership diagnosis, no model fitting or performance based filtering',
  'period':['2007-01-01','2021-12-31'],'membership':'start<=signal_date<end; three primary boundary checks only, not global certification',
  'return_flags':'abs daily adjusted return>50% or gross outside[0.2,3] are review flags, not row deletion',
  'unit_change_flags':'abs(log(close gross/adjusted gross))>0.15; possible split/distribution, not automatic error',
  'hard_exclusions':sorted(HARD),'input_hashes':hashes,'models_fitted':0,'chosen_before_computing_this_study':True})
 ints=pd.read_csv(ROOT/INPUTS['registry'],dtype=str).fillna('')
 ints['start']=pd.to_datetime(ints.start_date);ints['end']=pd.to_datetime(ints.end_date.replace('','2100-01-01'))
 ints=ints[(ints.start<=pd.Timestamp('2021-12-31'))&(ints.end>pd.Timestamp('2007-01-01'))].copy()
 pilot=pd.read_csv(ROOT/INPUTS['pilot'],parse_dates=['date']);pilot['panel_source']='existing'
 recovered=pd.read_csv(ROOT/INPUTS['recovered'],parse_dates=['date']);recovered['panel_source']='recovered'
 panel=pd.concat([pilot,recovered],ignore_index=True).sort_values(['ticker','date'],kind='stable').reset_index(drop=True)
 assert not panel.duplicated(['ticker','date']).any()
 assert panel.date.between('2007-01-01','2021-12-31').all()
 for col in ['open','high','low','close','adjclose','volume']:panel[col]=pd.to_numeric(panel[col],errors='coerce')
 panel['positive_adjusted']=np.isfinite(panel.adjclose)&panel.adjclose.gt(0)
 bad_ohlc=(~np.isfinite(panel[['open','high','low','close']]).all(axis=1)|panel[['open','high','low','close']].le(0).any(axis=1)
           |panel.low.gt(panel.high+1e-6)|panel.open.lt(panel.low-1e-6)|panel.open.gt(panel.high+1e-6)
           |panel.close.lt(panel.low-1e-6)|panel.close.gt(panel.high+1e-6))
 panel['ohlc_structure_flag']=bad_ohlc
 grouped=panel.groupby('ticker',sort=False)
 panel['previous_date']=grouped.date.shift()
 panel['adjusted_gross']=panel.adjclose/grouped.adjclose.shift()
 panel['close_gross']=panel.close/grouped.close.shift()
 panel['large_adjusted_move']=panel.adjusted_gross.notna()&((panel.adjusted_gross-1).abs()>.5)
 panel['extreme_adjusted_move']=panel.adjusted_gross.notna()&(~panel.adjusted_gross.between(.2,3))
 panel['basis_change_flag']=np.isfinite(panel.close_gross)&np.isfinite(panel.adjusted_gross)&panel.close_gross.gt(0)&panel.adjusted_gross.gt(0)&np.log(panel.close_gross/panel.adjusted_gross).abs().gt(.15)
 quality=panel.groupby(['ticker','panel_source']).agg(rows=('date','size'),first_date=('date','min'),last_date=('date','max'),
  invalid_adjusted_rows=('positive_adjusted',lambda s:int((~s).sum())),ohlc_structure_flags=('ohlc_structure_flag','sum'),large_adjusted_moves=('large_adjusted_move','sum'),
  extreme_adjusted_moves=('extreme_adjusted_move','sum'),basis_change_flags=('basis_change_flag','sum')).reset_index()
 quality['identity_status']='literal_symbol_candidate_not_security_admission'
 quality['price_basis_status']='adjusted_analytical_proxy_only_nominal_execution_unadmitted'
 quality['hard_excluded']=quality.ticker.isin(HARD)
 quality.to_csv(OUT/'series_quality.csv',index=False)
 anomalies=panel[panel.large_adjusted_move|panel.basis_change_flag|panel.ohlc_structure_flag].copy()
 # Source event matches annotate the flag; provider split is not asserted an economic split.
 actions=[json.loads(x) for x in (ROOT/INPUTS['corporate_actions']).read_text(encoding='utf8').splitlines() if x.strip()]
 eventmap={}
 for action in actions:
  key=(action['ticker'],action['date']);eventmap.setdefault(key,[]).append(action['event_type'])
 anomalies['provider_events_same_date']=[','.join(sorted(eventmap.get((row.ticker,row.date.strftime('%Y-%m-%d')),[]))) for row in anomalies.itertuples()]
 anomalies['decision']='review_only_no_outcome_based_deletion'
 columns=['ticker','panel_source','date','previous_date','open','high','low','close','adjclose','adjusted_gross','close_gross','large_adjusted_move','extreme_adjusted_move','basis_change_flag','ohlc_structure_flag','provider_events_same_date','decision']
 anomalies[columns].to_csv(OUT/'price_review_flags.csv',index=False)
 # Membership restriction uses only date/symbol intervals, never endpoint outcomes.
 panel['within_membership']=False
 panel['interval_id']=''
 for idx,interval in ints.iterrows():
  selected=(panel.ticker==interval.ticker)&panel.date.ge(interval.start)&panel.date.lt(interval.end)
  assert not panel.loc[selected,'within_membership'].any(),'Overlapping intervals for same symbol'
  panel.loc[selected,'within_membership']=True;panel.loc[selected,'interval_id']=f'registry_row:{idx}'
 overlap=panel.groupby('ticker').agg(membership_daily_rows=('within_membership','sum')).reset_index()
 quality=quality.merge(overlap,on='ticker',validate='one_to_one')
 quality['no_price_membership_overlap']=quality.membership_daily_rows.eq(0)
 quality.to_csv(OUT/'series_quality.csv',index=False)
 # Same global month ends as the earlier price panel, not each ticker's truncated last day.
 month_ends=pilot.groupby(pilot.date.dt.to_period('M')).date.max().sort_values()
 monthly=panel[panel.date.isin(month_ends.values)].copy()
 nextdates={day:month_ends.get(month+1,pd.NaT) for month,day in month_ends.items()}
 monthly['next_global_month_end']=monthly.date.map(nextdates)
 endpoint=panel[['ticker','date','adjclose']].rename(columns={'date':'next_global_month_end','adjclose':'next_adjclose'})
 monthly=monthly.merge(endpoint,on=['ticker','next_global_month_end'],how='left',validate='one_to_one')
 monthly['next_endpoint_known']=monthly.next_adjclose.notna()
 monthly['next_month_return_proxy']=monthly.next_adjclose/monthly.adjclose-1
 monthly['source_hard_excluded']=monthly.ticker.isin(HARD)
 monthly['analysis_candidate']=monthly.within_membership&monthly.positive_adjusted&~monthly.source_hard_excluded
 monthly['identity_admitted_for_backtest']=False
 monthly['price_basis_admitted_for_execution']=False
 monthly['membership_boundary_globally_verified']=False
 monthly['registry_month']=monthly.date.dt.strftime('%Y-%m')
 # All price candidates retained; a restricted view is separately named.
 outcols=['instrument_id','ticker','panel_source','registry_month','date','interval_id','within_membership','adjclose','next_global_month_end','next_endpoint_known','next_adjclose','next_month_return_proxy','source_hard_excluded','analysis_candidate','ohlc_structure_flag','identity_admitted_for_backtest','price_basis_admitted_for_execution','membership_boundary_globally_verified']
 monthly[outcols].to_csv(DATA/'all_month_end_candidates.csv.gz',index=False,compression='gzip')
 restricted=monthly[monthly.analysis_candidate].copy()
 restricted[outcols].to_csv(DATA/'restricted_historical_monthly_candidates.csv.gz',index=False,compression='gzip')
 def count_row(day):
  g=monthly[monthly.date==day];eligible=g[g.analysis_candidate]
  expected=ints[(ints.start<=day)&(ints.end>day)].ticker.nunique()
  return {'date':str(day.date()),'expected_registry_symbols':int(expected),'unrestricted_candidate_prices':len(g),'existing_prices_inside_membership':int(((g.panel_source=='existing')&g.within_membership).sum()),
    'recovered_prices_inside_membership':int(((g.panel_source=='recovered')&g.within_membership).sum()),'restricted_analysis_candidates':len(eligible),'known_next_endpoints':int(eligible.next_endpoint_known.sum()),
    'unknown_next_endpoints':int((~eligible.next_endpoint_known).sum()),'known_labels_not_used_for_admission':True}
 counts=pd.DataFrame([count_row(day) for day in month_ends]);counts.to_csv(OUT/'restricted_coverage_by_month.csv',index=False)
 old=pd.read_csv(ROOT/INPUTS['old_panel'],usecols=['instrument_id','signal_date','signal_month','market_features_complete'])
 old['ticker']=old.instrument_id.str.replace('research_symbol:','',regex=False);old['signal_date']=pd.to_datetime(old.signal_date)
 old['within_membership']=False
 for interval in ints.itertuples():old.loc[(old.ticker==interval.ticker)&old.signal_date.ge(interval.start)&old.signal_date.lt(interval.end),'within_membership']=True
 oldcounts=old.groupby('signal_month').agg(original_panel_rows=('ticker','size'),outside_membership_rows=('within_membership',lambda x:int((~x).sum())),complete_market_rows=('market_features_complete','sum')).reset_index()
 oldcounts.to_csv(OUT/'existing_model_panel_membership_diagnosis.csv',index=False)
 # Six aliases become explicit dated resolution records, not automatic price stitching.
 aliases=json.loads((ROOT/INPUTS['aliases']).read_text(encoding='utf8'))['cases']
 mapping=[]
 for item in aliases:
  row=dict(item)
  row['evidence_origin']=INPUTS['aliases'];row['evidence_file_sha256']=hashes[INPUTS['aliases']]
  row['read_status_this_study']='previously_read_primary_case_table_reused_not_new_full_filing_audit'
  row['usable_as_historical_predictor']=False
  row['price_stitching_authorized']=False
  if 'successor_symbol' in item:
   row['old_symbol_valid_before']=item['effective_date'];row['successor_symbol_valid_from']=item['effective_date']
   row['resolution']='dated_alias_fact_resolved_current_directory_not_used_for_join'
  elif item.get('share_class'):
   row['resolution']='share_class_and_transport_alias_resolved_keep_classes_separate'
  else:row['resolution']='corporate_successor_or_merger_not_renaming_quarantined'
  mapping.append(row)
 dump(OUT/'dated_identity_map.json',{'scope':'Six primary-backed rename facts and separate class/merger/successor cases. Dated forensic identity references only, not full price identity certification.','cases':mapping})
 zero=quality[quality.no_price_membership_overlap]
 zero.to_csv(OUT/'no_membership_price_overlap.csv',index=False)
 summary={
  'status':'completed_bounded_data_diagnosis','sources':{'existing_series':int(pilot.ticker.nunique()),'recovered_series':int(recovered.ticker.nunique()),'combined_series':int(panel.ticker.nunique()),'daily_rows':len(panel)},
  'duplicate_ticker_dates':int(panel.duplicated(['ticker','date']).sum()),'registry_overlap_symbols':int(ints.ticker.nunique()),
  'all_price_month_end_cells':len(monthly),'restricted_analysis_candidate_cells':len(restricted),'restricted_known_label_cells':int(restricted.next_endpoint_known.sum()),'restricted_unknown_label_cells':int((~restricted.next_endpoint_known).sum()),
  'restricted_existing_cells':int((restricted.panel_source=='existing').sum()),'restricted_recovered_cells':int((restricted.panel_source=='recovered').sum()),
  'no_membership_price_overlap_series':len(zero),'no_overlap_symbols':sorted(zero.ticker.tolist()),
  'old_model_panel_rows':len(old),'old_model_panel_outside_membership':int((~old.within_membership).sum()),
  'old_complete_feature_rows_outside_membership':int((~old.within_membership&old.market_features_complete).sum()),
  'large_adjusted_move_rows':int(panel.large_adjusted_move.sum()),'extreme_adjusted_move_rows':int(panel.extreme_adjusted_move.sum()),'ohlc_structure_flag_rows':int(panel.ohlc_structure_flag.sum()),'basis_change_flag_rows':int(panel.basis_change_flag.sum()),
  'six_dated_aliases':sum('successor_symbol' in a for a in aliases),'separate_share_class_cases':sum('share_class' in a for a in aliases),
  'three_boundary_cases':'FB2013after-close→nextsession2013-12-23, TWTR2018-06-07, TSLA2020-12-21 primary-confirmed; other boundaries unverified',
  'selection_warning':'The old retrospective2021cohort uses pre-membership data. That is not automatically invalid as a broad training pool, but is not a historical index-eligible investment backtest.',
  'label_warning':'Next-month endpoint and return are diagnostic columns only; never use known target availability as a signal-time selection rule.',
  'models_fitted':0,'global_identity_admission':False,'global_nominal_execution_admission':False,'existing_runs_modified':False,
 }
 dump(OUT/'summary.json',summary)
 dump(OUT/'admission.json',{'status':'restricted_analytical_candidate_view_prepared_not_full_backtest_admission','usable_for':'next research proposal with explicit identity/basis limitations and common-date comparisons',
  'not_authorized':['global permanent identities','nominal trade execution','unknown terminal returns replaced by zero','automatic alias or CIK stitching','survivorship-free/fullmarket claims'],
  'signals':'Membership filter and positive current price only; hard prior exclusions preserved; next outcome never determines analysis_candidate.',
  'data':'data/iterations/data_bottlenecks_20261117/restricted_historical_monthly_candidates.csv.gz'})
 dump(OUT/'run_manifest.json',{'created_at':datetime.now(timezone.utc).isoformat(),'input_hashes':hashes,'code_sha256':sha(Path(__file__)),'models_fitted':0,
  'files':[{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(list(OUT.iterdir())+list(DATA.iterdir())) if p.is_file() and p.name!='run_manifest.json']})
 print(json.dumps(summary))


if __name__=='__main__':main()
