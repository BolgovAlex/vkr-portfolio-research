from pathlib import Path
import csv, gzip, hashlib, io, json, zipfile
from datetime import datetime, timezone
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/data_identity_20261117'
OUT.mkdir(parents=True,exist_ok=True)
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def dump(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')

registry=ROOT/'.research_work/sp500_intervals_received.csv'
prices=ROOT/'data/first_research_us/price_inputs/prices_daily.csv.gz'
archive=ROOT/'.research_work/first_research/prices/cache/full_history.zip'
prediction=ROOT/'research/first_research/runs/forecast_pilot_20261117_r2_01/evaluation_predictions.csv.gz'
dump(OUT/'study_config.json',{'question':'Literal historical membership/price coverage, missing endpoint audit and archive recovery; no outcomes used for model selection','start':'2007-01-01','end':'2021-12-31','membership_interval':'start<=date<end; inherited source convention not independently confirmed','identity_policy':'Exact symbol is a coverage candidate, never automatic identity admission. No silent renaming/stitching.','source_sha256':{p.relative_to(ROOT).as_posix():sha(p) for p in [registry,prices,archive,prediction]},'models_fitted':0})
intervals=pd.read_csv(registry,dtype=str).fillna('')
intervals['start']=pd.to_datetime(intervals.start_date)
intervals['end']=pd.to_datetime(intervals.end_date.replace('', '2100-01-01'))
active=intervals[(intervals.start<=pd.Timestamp('2021-12-31'))&(intervals.end>pd.Timestamp('2007-01-01'))].copy()
p=pd.read_csv(prices,parse_dates=['date'])
assert not p.duplicated(['ticker','date']).any()
existing=set(p.ticker)
dates=p.groupby(p.date.dt.to_period('M')).date.max().sort_values()
date_to_month={d.strftime('%Y-%m-%d'):str(d.to_period('M')) for d in dates}
source_keys=set(zip(p.ticker,p.date.dt.strftime('%Y-%m-%d')))
hard={'CTRA','FB'}
symbols=sorted(set(active.ticker))
missing=sorted(set(symbols)-existing)
additional={}; recovery=[]
with zipfile.ZipFile(archive) as z:
 members={Path(n).stem:n for n in z.namelist() if n.startswith('full_history/') and n.endswith('.csv')}
 with gzip.open(OUT/'additional_historical_prices.csv.gz','wt',encoding='utf8',newline='') as f:
  fields=['instrument_id','ticker','date','open','high','low','close','adjclose','volume','source','identity_status']
  writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
  for ticker in missing:
   member=members.get(ticker)
   if not member:
    recovery.append({'ticker':ticker,'status':'exact_member_absent','rows':0});continue
   raw=z.read(member)
   frame=pd.read_csv(io.BytesIO(raw));frame.columns=[s.strip().lower() for s in frame]
   frame['date']=pd.to_datetime(frame.date,errors='coerce')
   frame=frame[frame.date.between('2007-01-01','2021-12-31')].copy()
   frame['adj close']=pd.to_numeric(frame['adj close'],errors='coerce')
   frame=frame[np.isfinite(frame['adj close'])&(frame['adj close']>0)].copy()
   conflicts=frame[frame.duplicated('date',keep=False)].drop_duplicates().duplicated('date').sum()
   if conflicts:
    recovery.append({'ticker':ticker,'status':'quarantine_duplicate_date_conflict','rows':0,'member':member,'member_sha256':hashlib.sha256(raw).hexdigest()});continue
   frame=frame.drop_duplicates('date').sort_values('date')
   if frame.empty:
    recovery.append({'ticker':ticker,'status':'member_no_valid_period_rows','rows':0,'member':member});continue
   gross=frame['adj close']/frame['adj close'].shift(1)
   extremes=int(((gross<.2)|(gross>3)).sum())
   keys=set(frame.date.dt.strftime('%Y-%m-%d'))
   additional[ticker]=keys
   for row in frame.to_dict('records'):
    writer.writerow({'instrument_id':'unverified_historical_symbol:'+ticker,'ticker':ticker,'date':row['date'].strftime('%Y-%m-%d'),'adjclose':row['adj close'],**{k:row.get(k,'') for k in ['open','high','low','close','volume']},'source':'FNSPID_pinned_exact_member','identity_status':'quarantine_pending_historical_security_and_price_basis_review'})
   recovery.append({'ticker':ticker,'status':'extracted_unverified_series','rows':len(frame),'first_date':frame.date.min().strftime('%Y-%m-%d'),'last_date':frame.date.max().strftime('%Y-%m-%d'),'extreme_adjusted_ratio_count':extremes,'member':member,'member_sha256':hashlib.sha256(raw).hexdigest()})
pd.DataFrame(recovery).to_csv(OUT/'archive_recovery.csv',index=False)
snapshot_rows=[];cells=[]
for day in dates:
 d=day.strftime('%Y-%m-%d');month=str(day.to_period('M'))
 selected=active[(active.start<=day)&(active.end>day)]
 expected=set(selected.ticker)
 broad={t for t in expected if (t,d) in source_keys}
 admitted=broad-hard
 recovered={t for t in expected if d in additional.get(t,set())}
 snapshot_rows.append({'month':month,'snapshot_date':d,'registry_rows':len(selected),'unique_expected_symbols':len(expected),'same_symbol_existing_price_cells':len(broad),'same_symbol_eligible_pilot_cells':len(admitted),'additional_unverified_price_cells':len(recovered),'combined_literal_candidate_cells':len(broad|recovered),'existing_literal_coverage':len(broad)/len(expected),'combined_literal_candidate_coverage':len(broad|recovered)/len(expected)})
 for t in sorted(expected):
  cells.append({'month':month,'snapshot_date':d,'ticker':t,'existing_exact_price':t in broad,'pilot_hard_excluded':t in hard,'new_archive_exact_price':t in recovered,'identity_admitted_for_backtest':False})
snap=pd.DataFrame(snapshot_rows);snap.to_csv(OUT/'coverage_by_month.csv',index=False)
pd.DataFrame(cells).to_csv(OUT/'membership_price_cells.csv.gz',index=False,compression='gzip')
existing_limits=p.groupby('ticker').date.agg(['min','max'])
census=[]
for t in symbols:
 ints=active[active.ticker==t]
 candidate=[x for x in recovery if x['ticker']==t]
 census.append({'ticker':t,'intervals_in_period':len(ints),'first_membership_start':ints.start.min().strftime('%Y-%m-%d'),'last_membership_end':ints.end.max().strftime('%Y-%m-%d'),'still_member_20211231':bool(((ints.start<=pd.Timestamp('2021-12-31'))&(ints.end>pd.Timestamp('2021-12-31'))).any()),'has_existing_series':t in existing,'existing_first_date':existing_limits.loc[t,'min'].strftime('%Y-%m-%d') if t in existing else '', 'existing_last_date':existing_limits.loc[t,'max'].strftime('%Y-%m-%d') if t in existing else '', 'archive_recovery_status':candidate[0]['status'] if candidate else 'not_needed_existing_series','historical_identity_status':'unverified_exact_symbol_candidate'})
census=pd.DataFrame(census);census.to_csv(OUT/'historical_symbol_census.csv',index=False)
census[~census.still_member_20211231].to_csv(OUT/'former_members_in_period.csv',index=False)
census[~census.has_existing_series].to_csv(OUT/'missing_from_existing_panel.csv',index=False)
pred=pd.read_csv(prediction,parse_dates=['signal_date'])
missing_labels=pred[~np.isfinite(pred.target)].copy()
audit=[]
for row in missing_labels.to_dict('records'):
 t=row['instrument_id'].split(':',1)[1];signal=row['signal_date'];nextmonth=signal.to_period('M')+1;nextday=dates.get(nextmonth,pd.NaT)
 series=p[p.ticker==t]
 after=series[(series.date>signal)&(series.date.dt.to_period('M')==nextmonth)]
 audit.append({'instrument_id':row['instrument_id'],'ticker':t,'signal_date':signal.strftime('%Y-%m-%d'),'expected_next_month':str(nextmonth),'expected_global_month_end':nextday.strftime('%Y-%m-%d') if pd.notna(nextday) else '', 'last_source_observation':series.date.max().strftime('%Y-%m-%d'),'observations_next_month':len(after),'last_observation_next_month':after.date.max().strftime('%Y-%m-%d') if len(after) else '', 'reason':'next_month_has_prices_but_exact_global_month_end_missing' if len(after) else 'no_next_month_source_prices','interpretation':'Missing in source snapshot; not proof of delisting, bankruptcy or zero return'})
assert len(audit)==22
pd.DataFrame(audit).to_csv(OUT/'missing_label_cases.csv',index=False)
summary={'status':'completed_data_coverage_audit','registry_interval_rows_all':len(intervals),'registry_unique_symbols_all':int(intervals.ticker.nunique()),'interval_rows_overlapping_2007_2021':len(active),'historical_symbols_in_period':len(symbols),'existing_series_all':len(existing),'existing_series_intersect_historical_symbols':len(set(symbols)&existing),'historical_symbols_missing_from_existing':len(missing),'former_member_symbols':int((~census.still_member_20211231).sum()),'new_archive_series_extracted':len(additional),'new_archive_rows':sum(x['rows'] for x in recovery),'monthly_expected_symbols_min':int(snap.unique_expected_symbols.min()),'monthly_expected_symbols_max':int(snap.unique_expected_symbols.max()),'existing_literal_coverage_mean':float(snap.existing_literal_coverage.mean()),'existing_literal_coverage_min':float(snap.existing_literal_coverage.min()),'combined_literal_candidate_coverage_mean':float(snap.combined_literal_candidate_coverage.mean()),'combined_literal_candidate_coverage_min':float(snap.combined_literal_candidate_coverage.min()),'missing_evaluation_labels':len(audit),'missing_label_symbols':sorted(set(x['ticker'] for x in audit)),'labels_reason_counts':dict(pd.Series([x['reason'] for x in audit]).value_counts().astype(int).items()),'models_fitted':0,'G2_closed':False,'historical_security_identity_globally_verified':False,'limits':['Half-open membership convention inherited; original interval boundaries not independently verified.','Literal ticker match is only coverage, not security identity or original price-basis verification.','Former index member is not necessarily delisted.','Additional archive rows are quarantined and never merged into the original accepted pilot.','No future outcome labels or strategy performance used for asset choice.']}
dump(OUT/'summary.json',summary)
dump(OUT/'data_admission.json',{'status':'coverage_audit_complete_identity_gate_open','forecast_scope':'Existing497-series pilot remains unchanged','additional_archive_scope':'Raw historical recovery only, all series quarantined pending identity/price/event checks','backtest_admitted':False,'required_next':['Verify permanent security keys and interval boundaries','Validate renamed symbols and price share basis','Corporate events, terminal distributions and nontrading endpoints','Dated fundamental crosswalk'],'outputs':['coverage_by_month.csv','historical_symbol_census.csv','former_members_in_period.csv','missing_label_cases.csv','additional_historical_prices.csv.gz','archive_recovery.csv']})
dump(OUT/'run_manifest.json',{'started_scope':'data-only audit and recovery','ended_at':datetime.now(timezone.utc).isoformat(),'code_sha256':sha(Path(__file__)),'files':[{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(OUT.iterdir()) if p.is_file() and p.name!='run_manifest.json']})
print(json.dumps(summary,ensure_ascii=True))
