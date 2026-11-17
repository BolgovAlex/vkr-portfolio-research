"""Data-only SEC expansion. No price outcomes or model fitting."""
from pathlib import Path
from datetime import date, timedelta, datetime, timezone
from collections import defaultdict, Counter
import csv, gzip, hashlib, json, math, io, time
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[3]
BASE=ROOT/'data/first_research_us/fundamental_inputs'
RAW=BASE/'raw_sec'
OUT=ROOT/'research/iterations/fundamentals_20261117'
DATA=ROOT/'data/iterations/fundamentals_20261117'
DEFS={
 'cash_to_assets':('CashAndCashEquivalentsAtCarryingValue','instant','Cash and cash equivalents; restricted cash is not added'),
 'liabilities_to_assets':('Liabilities','instant','Total liabilities / period-end assets'),
 'total_equity_including_nci_to_assets':('StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest','instant','Total equity including noncontrolling interests; not substituted for parent equity'),
 'consolidated_profit_to_assets_end':('ProfitLoss','annual_flow','Consolidated profit/loss; not substituted for parent NetIncomeLoss'),
 'asset_growth_same_filing':('Assets','growth','Assets_end / comparable prior Assets in same filing - 1'),
}
AUDIT_TAGS=['Assets','StockholdersEquity','StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest',
 'NetIncomeLoss','ProfitLoss','NetCashProvidedByUsedInOperatingActivities',
 'NetCashProvidedByUsedInOperatingActivitiesContinuingOperations','CashAndCashEquivalentsAtCarryingValue','Liabilities']


def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()


def dump(name,obj):
 (OUT/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')


def writecsv(path,rows):
 if not rows:return
 opener=gzip.open if path.suffix=='.gz' else open
 with opener(path,'wt',encoding='utf8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def main():
 OUT.mkdir(parents=True,exist_ok=True);DATA.mkdir(parents=True,exist_ok=True)
 if (OUT/'summary.json').exists():raise FileExistsError('Preserve completed study')
 begin=time.perf_counter()
 cfg={'id':'fundamental-data-iteration-20261117-01','purpose':'Annual expansion,46missingcases, quarterly availability and descriptive diagnostics; no fitted models',
      'filed_max_exclusive':'2022-01-01','period_end_min':'2005-01-01','period_end_max_exclusive':'2022-01-01',
      'signals':'Month-end dates from frozen prepared price panel, 2007-2021 only',
      'maximum_age_days':550,'annual_duration':[330,400],'direct_quarter_duration':[75,105],
      'annual_forms':['10-K','10-K/A'],'quarter_forms':['10-Q','10-Q/A'],
      'availability':'filed strictly earlier than signal; filed+1 calendar day <= signal; no exact intraday publication claim',
      'coherence':'Same CIK/accession/end/USD; unique numeric value for each selected concept/start. Conflicting same-day versions rejected.',
      'definitions':DEFS,'ambiguity_policy':'Exclude a cell containing multiple distinct values, never pick by ordering',
      'not_admitted':['E/P','B/P','historical SIC/sector','CFOcontinuing as replacement for total CFO','ProfitLoss as replacement for parent NI','total equity inclNCI as replacement for parent equity'],
      'models_fitted':0,'source':'https://www.sec.gov/search-filings/edgar-application-programming-interfaces'}
 dump('study_config.json',cfg)
 mapping=list(csv.DictReader((BASE/'issuer_mapping_candidates.csv').open(encoding='utf8')))
 bycik=defaultdict(list)
 for x in mapping:
  if x['cik'] and x['ticker'] not in {'CTRA','FB'}:bycik[x['cik']].append(x['ticker'])
 prior_missing=json.loads((BASE/'missing_annual_cohort_reasons.json').read_text(encoding='utf8'))
 missing_ciks={x['cik'] for x in prior_missing}
 panel=pd.read_csv(ROOT/'research/first_research/runs/forecast_pilot_20261117_r2_01/prepared_panel.csv.gz',usecols=['signal_date'])
 months=sorted(panel.signal_date.unique());monthdates={m:date.fromisoformat(m) for m in months}
 diagnostics=Counter();cohorts=[];monthly=[];concepts={};sources=[];missing_audit=[];quarters=[];sectors=[];checks=[]
 for index,(cik,tickers) in enumerate(sorted(bycik.items())):
  path=RAW/'companyfacts'/f'CIK{cik}.json';rawbytes=path.read_bytes();data=json.loads(rawbytes)
  assert int(data['cik'])==int(cik)
  rawsha=hashlib.sha256(rawbytes).hexdigest()
  sources.append({'cik':cik,'path':path.relative_to(ROOT).as_posix(),'bytes':len(rawbytes),'sha256':rawsha,'url':f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json'})
  sub=json.loads((RAW/'submissions'/f'CIK{cik}.json').read_text(encoding='utf8'))
  sectors.append({'cik':cik,'tickers':'|'.join(tickers),'current_sic':sub.get('sic'),'description':sub.get('sicDescription'),
                  'historical_admission':False,'reason':'Current snapshot field has no dated effective history; not backfilled into signals'})
  groups=defaultdict(lambda:defaultdict(set));fileds=defaultdict(list);counts=Counter()
  for tag in AUDIT_TAGS:
   concept=data.get('facts',{}).get('us-gaap',{}).get(tag,{})
   concepts.setdefault(tag,{'tag':tag,'label':concept.get('label'),'description':concept.get('description'),'example_source':sources[-1]['url'],'example_cik':cik})
   if not concepts[tag].get('description') and concept.get('description'):
    concepts[tag].update({'label':concept.get('label'),'description':concept.get('description'),'example_source':sources[-1]['url'],'example_cik':cik})
   for p in concept.get('units',{}).get('USD',[]):
    end,filed,start,form=p.get('end',''),p.get('filed',''),p.get('start',''),p.get('form','')
    if not ('2005-01-01'<=end<'2022-01-01' and filed and filed<'2022-01-01'):continue
    try:value=float(p['val']);dur=(date.fromisoformat(end)-date.fromisoformat(start)).days+1 if start else None
    except (ValueError,TypeError,KeyError):continue
    if not math.isfinite(value):continue
    if form in {'10-Q','10-Q/A'}:
     category='instant' if not start else ('direct_75_105_day_flow' if 75<=dur<=105 else ('YTD_106_300_day_flow' if 106<=dur<=300 else 'other_duration'))
     counts[(tag,'quarter_'+category)]+=1
    if form not in {'10-K','10-K/A'}:continue
    valid=not start if tag in {'Assets','StockholdersEquity','StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest','Liabilities','CashAndCashEquivalentsAtCarryingValue'} else start and 330<=dur<=400
    if not valid:continue
    acc=p.get('accn')
    if not acc:continue
    counts[(tag,'annual')]+=1
    groups[(acc,end)][(tag,start)].add(value);fileds[(acc,end)].append(filed)
  issuer=[];featurecounts=Counter()
  for (acc,end),cells in groups.items():
   assets=cells.get(('Assets',''),set())
   if len(assets)!=1 or next(iter(assets))<=0:continue
   a=next(iter(assets));filed=max(fileds[(acc,end)])
   for name,(tag,kind,_) in DEFS.items():
    start='';den=a;num=None;priorend=''
    if kind=='growth':
     previous=[]
     for (otheracc,otherend),othercells in groups.items():
      if otheracc!=acc:continue
      gap=(date.fromisoformat(end)-date.fromisoformat(otherend)).days
      vals=othercells.get(('Assets',''),set())
      if 330<=gap<=400 and len(vals)==1 and next(iter(vals))>0:previous.append((otherend,next(iter(vals))))
     if len(previous)!=1:continue
     priorend,den=previous[0];num=a;value=num/den-1
    elif kind=='annual_flow':
     candidates=[(st,next(iter(vals))) for (t,st),vals in cells.items() if t==tag and st and len(vals)==1]
     if len(candidates)!=1:continue
     start,num=candidates[0];value=num/a
    else:
     vals=cells.get((tag,''),set())
     if len(vals)!=1:continue
     num=next(iter(vals));value=num/a
    item={'cik':cik,'feature':name,'tag':tag,'value':value,'numerator':num,'denominator':den,
          'period_start':start,'period_end':end,'prior_period_end':priorend,'source_filed':filed,
          'available_date':(date.fromisoformat(filed)+timedelta(days=1)).isoformat(),'accn':acc,'source_sha256':rawsha}
    issuer.append(item);featurecounts[name]+=1
  cohorts.extend(issuer)
  for name in DEFS:
   candidates=[x for x in issuer if x['feature']==name]
   for m in months:
    elig=[x for x in candidates if x['source_filed']<m and x['available_date']<=m and x['period_end']<m and 0<=(monthdates[m]-date.fromisoformat(x['period_end'])).days<=550]
    if not elig:continue
    latest=max(x['period_end'] for x in elig);elig=[x for x in elig if x['period_end']==latest]
    lastfiled=max(x['source_filed'] for x in elig);elig=[x for x in elig if x['source_filed']==lastfiled]
    if len({(x['value'],x['period_start'],x['prior_period_end']) for x in elig})!=1:
     diagnostics['ambiguous_same_day_versions']+=1;continue
    chosen=sorted(elig,key=lambda x:x['accn'])[-1]
    for ticker in tickers:
     monthly.append({'instrument_id':'research_symbol:'+ticker,'ticker':ticker,'cik':cik,'signal_date':m,
                     **{k:v for k,v in chosen.items() if k!='cik'},'reporting_age_days':(monthdates[m]-date.fromisoformat(chosen['period_end'])).days,
                     'identity_status':'current_mapping_unverified_historically'})
  for tag in AUDIT_TAGS:
   quarters.append({'cik':cik,'tickers':'|'.join(tickers),'tag':tag,'annual_rows':counts[(tag,'annual')],
                    'quarter_instant_rows':counts[(tag,'quarter_instant')],'quarter_direct_flow_rows':counts[(tag,'quarter_direct_75_105_day_flow')],
                    'quarter_YTD_rows':counts[(tag,'quarter_YTD_106_300_day_flow')],'quarter_other_duration_rows':counts[(tag,'quarter_other_duration')]})
  if cik in missing_ciks:
   missing_audit.append({'cik':cik,'tickers':'|'.join(tickers),'original_reason':next(x['reason_class'] for x in prior_missing if x['cik']==cik),
     **{tag+'_annual_rows':counts[(tag,'annual')] for tag in AUDIT_TAGS},
     **{f+'_new_cohorts':featurecounts[f] for f in DEFS},
     'replacement_policy':'Different scope concepts remain distinct features; original core feature names unchanged'})
  if (index+1)%100==0:print(json.dumps({'processed_issuers':index+1,'feature_versions':len(cohorts),'monthly_long_rows':len(monthly)}),flush=True)
 writecsv(DATA/'annual_feature_versions.csv.gz',cohorts);writecsv(DATA/'monthly_features_long.csv.gz',monthly)
 writecsv(OUT/'missing_46_diagnostics.csv',missing_audit);writecsv(OUT/'quarterly_availability_by_issuer_tag.csv',quarters);writecsv(OUT/'current_sector_quarantine.csv',sectors)
 dump('concept_dictionary.json',concepts);dump('input_manifest.json',{'sources':sources,'mapping_sha256':sha(BASE/'issuer_mapping_candidates.csv'),'code_sha256':sha(Path(__file__))})
 frame=pd.DataFrame(monthly)
 assert not frame.duplicated(['instrument_id','signal_date','feature']).any()
 assert frame.reporting_age_days.between(0,550).all()
 assert (frame.source_filed<frame.signal_date).all() and (frame.available_date<=frame.signal_date).all()
 assert frame.signal_date.max()<'2022-01-01'
 wide=frame.pivot(index=['instrument_id','signal_date'],columns='feature',values='value').reset_index()
 old=pd.read_csv(BASE/'monthly_features_fresh.csv')
 combined=old.merge(wide,on=['instrument_id','signal_date'],how='outer',validate='one_to_one')
 cols=list(DEFS)+['f_equity_to_assets','f_net_income_to_assets_end','f_operating_cashflow_to_assets_end']
 coverage=[];distribution=[]
 for y,g in combined.groupby(combined.signal_date.str[:4]):
  for col in cols:
   v=g[col].dropna();coverage.append({'year':y,'feature':col,'rows_in_union':len(g),'finite_rows':len(v),'fraction_of_union':len(v)/len(g),'unique_instruments':g.loc[g[col].notna(),'instrument_id'].nunique()})
 for col in cols:
  v=combined[col].dropna();distribution.append({'feature':col,'finite_rows':len(v),'negative_rows':int((v<0).sum()),'absolute_above_10_rows':int((abs(v)>10).sum()),'min':v.min(),'p01':v.quantile(.01),'median':v.median(),'p99':v.quantile(.99),'max':v.max()})
 writecsv(OUT/'coverage_by_year.csv',coverage);writecsv(OUT/'distributions.csv',distribution)
 corr=[]
 for month,g in combined.groupby('signal_date'):
  matrix=g[cols].corr(method='spearman',min_periods=100)
  for i,left in enumerate(cols):
   for right in cols[i+1:]:
    n=int(g[[left,right]].dropna().shape[0]);v=matrix.loc[left,right]
    if np.isfinite(v):corr.append({'month':month,'left':left,'right':right,'n':n,'spearman':v})
 writecsv(OUT/'correlations_by_month.csv',corr)
 pd.DataFrame(corr).groupby(['left','right']).agg(median_spearman=('spearman','median'),defined_months=('spearman','size'),minimum_pair_count=('n','min')).to_csv(OUT/'correlation_summary.csv')
 missing_pattern=combined[cols].notna().astype(int).astype(str).agg(''.join,axis=1).value_counts().rename_axis('pattern').reset_index(name='rows')
 missing_pattern.to_csv(OUT/'missing_patterns.csv',index=False)
 # Manual arithmetic records: recompute source sums and ratios, not model outputs.
 examples=[]
 for ticker in ['AAPL','CAT','ADM','TGT']:
  subset=frame[(frame.ticker==ticker)&(frame.signal_date=='2020-11-30')]
  for _,x in subset.iterrows():
   expected=x.numerator/x.denominator-(1 if x.feature=='asset_growth_same_filing' else 0)
   assert math.isclose(expected,x.value,rel_tol=1e-12,abs_tol=1e-12)
   examples.append({k:(v.item() if isinstance(v,np.generic) else v) for k,v in x.items()})
 dump('manual_arithmetic_cases.json',{'method':'Numerator/denominator independently recalculated; source concept and filing provenance saved. Not independent external financial statement verification.','cases':examples})
 admitted={name:{'definition':definition,'tag':tag,'scope':kind,'admission':'exploratory_dated_feature','rows':int((frame.feature==name).sum()),'CIKs':int(frame.loc[frame.feature==name,'cik'].nunique())} for name,(tag,kind,definition) in DEFS.items()}
 dump('feature_admission.json',{'status':'ready_for_parent_review','features':admitted,'scope':'Data-only exploratory dated issuer ratios; historical identity/PIT/backtest G2 not admitted','constraints':cfg,'future_restatement_rule':'Only source versions filed<2022 and strictly before each signal; source snapshot itself retrieved2026, not first vintage','quarterly_policy':'Only availability measured; direct75-105day flow distinguished from YTD. No YTD subtraction or annualization used.','sector_policy':'All current SIC fields quarantined from historical features. No dated classification source established.','excluded_concepts':cfg['not_admitted'],'data_sha256':sha(DATA/'monthly_features_long.csv.gz')})
 summary={'status':'completed_data_research_iteration','scope':'Expanded data view, missing46 diagnoses, quarterly availability, current-sector quarantine and diagnostics; no prediction experiment or portfolio admission',
 'issuers_processed':len(bycik),'original_missing_issuers':len(missing_ciks),'missing_cases_audited':len(missing_audit),
 'annual_feature_versions':len(cohorts),'monthly_long_rows':len(frame),'monthly_instrument_rows_in_union':len(wide),'monthly_issuers':frame.cik.nunique(),'monthly_tickers':frame.ticker.nunique(),
 'coverage_by_feature':admitted,'missing46_with_any_new_cohort':sum(any(x[f+'_new_cohorts']>0 for f in DEFS) for x in missing_audit),
 'quarterly_issuers_with_direct_NI':len({x['cik'] for x in quarters if x['tag']=='NetIncomeLoss' and x['quarter_direct_flow_rows']>0}),
 'quarterly_issuers_with_direct_CFO':len({x['cik'] for x in quarters if x['tag']=='NetCashProvidedByUsedInOperatingActivities' and x['quarter_direct_flow_rows']>0}),
 'current_SIC_rows_quarantined':len(sectors),'checks':{'unique_instrument_month_feature':True,'source_before_signal':True,'age_cap550':True,'all_values_finite':bool(np.isfinite(frame.value).all()),'period_after_2021_read_for_features':False},
 'models_fitted':0,'elapsed_seconds':time.perf_counter()-begin,'diagnostics':dict(diagnostics),'known_limits':['Current ticker-CIK links not historically established','Same-accession fact grouping lacks original contextRef in CompanyFacts','Alternative tags have distinct scopes and are not silent replacements','No marketcap/sharebase for E/P/B/P','No dated sector history']}
 dump('summary.json',summary)
 files=list(OUT.glob('*'))+list(DATA.glob('*'))
 dump('run_manifest.json',{'created_at':datetime.now(timezone.utc).isoformat(),'code_sha256':sha(Path(__file__)),'files':[{'path':p.relative_to(ROOT).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(files) if p.is_file()]})
 print(json.dumps(summary,default=lambda x:int(x) if isinstance(x,np.integer) else float(x)))


if __name__=='__main__':main()
