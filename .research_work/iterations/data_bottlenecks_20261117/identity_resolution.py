"""Resolve forensic alias references against six explicit SEC registrants."""
from pathlib import Path
import csv,json,hashlib
from datetime import datetime,timezone
import pandas as pd
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/data_bottlenecks_20261117'
DATA=ROOT/'data/iterations/data_bottlenecks_20261117'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,d):p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf8')

def main():
 cases=json.loads((OUT/'dated_identity_map.json').read_text(encoding='utf8'))['cases']
 aliases={x['symbol']:x for x in cases if 'successor_symbol' in x}
 identifiers={'ABC':'0001140859','ANTM':'0001156039','PKI':'0000031791','WLTW':'0001140536','VIAC':'0000813828','FB':'0001326801'}
 sources=[];rows=[]
 starts={'ABC':'2007-01-01','ANTM':'2014-12-03','PKI':'2007-01-01','WLTW':'2016-01-05','VIAC':'2019-12-05','FB':'2013-12-23'}
 for old,cik in identifiers.items():
  p=DATA/'identity_sources'/f'CIK{cik}.json';d=json.loads(p.read_text(encoding='utf8'))
  assert str(d['cik']).zfill(10)==cik
  fact=aliases[old]
  sources.append({'path':p.relative_to(ROOT).as_posix(),'sha256':sha(p),'url':f'https://data.sec.gov/submissions/CIK{cik}.json','http_status':200,'retrieved_on':'2026-11-17','name':d['name'],'current_tickers':d.get('tickers',[]),'former_names':d.get('formerNames',[]),'limit':'SEC formerNames dates are filing/name history, not stock-trading effective dates; current snapshot does not certify every historical share class.'})
  base={'registry_label':old,'issuer_cik':cik,'issuer_reference_name_current':d['name'],'share_class':'B' if old=='VIAC' else 'A' if old=='FB' else 'not_independently_resolved_here',
   'source_release':fact['source'],'SEC_snapshot':p.relative_to(ROOT).as_posix(),'SEC_snapshot_sha256':sha(p),'price_stitching_authorized':False,'decision_predictor':False,'security_identity_scope':'issuer_alias_reference_only_not_permanent_security_admission'}
  rows.append({**base,'observed_historical_symbol':old,'valid_from_in_candidate_view':starts[old],'valid_until_exclusive':fact['effective_date'],'start_boundary_scope':'registry_or_analysis_period_boundary; validate separately except independently sourced ticker-change dates'})
  rows.append({**base,'observed_historical_symbol':fact['successor_symbol'],'valid_from_in_candidate_view':fact['effective_date'],'valid_until_exclusive':'','start_boundary_scope':'primary rename release confirmed'})
  if old=='ANTM':
   rows.append({**base,'observed_historical_symbol':'WLP','valid_from_in_candidate_view':'2007-01-01','valid_until_exclusive':'2014-12-03','start_boundary_scope':'analysis begins2007; WLP→ANTM effective2014-12-03 confirmed by OCC memo35702','source_release':'https://www.miaxglobal.com/sites/default/files/alert-files/WLP_NameSymbol_change_ANTM.pdf'})
 with (OUT/'issuer_alias_crosswalk.csv').open('w',encoding='utf8',newline='') as f:
  fields=list(rows[0]);w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
 dump(OUT/'identity_source_register.json',{'retrieved_at':datetime.now(timezone.utc).isoformat(),'SEC_responses':sources,'current_directory_join_used':False,'historical_VIAC_current_PARA_collision':'CIK813828 is explicit historical issuer. Do not substitute current PARA/Parabolic CIK1826011.'})
 monthly=pd.read_csv(DATA/'all_month_end_candidates.csv.gz',parse_dates=['date'])
 snapshots=[]
 for row in monthly[monthly.ticker.isin(identifiers)].itertuples():
  reference=[x for x in rows if x['registry_label']==row.ticker and x['valid_from_in_candidate_view']<=str(row.date.date()) and (not x['valid_until_exclusive'] or str(row.date.date())<x['valid_until_exclusive'])]
  assert len(reference)<=1,(row.ticker,row.date,reference)
  ref=reference[0] if reference else {'observed_historical_symbol':'unresolved_previous_symbol','issuer_cik':identifiers[row.ticker]}
  snapshots.append({'signal_date':str(row.date.date()),'registry_label':row.ticker,'source_series_symbol':row.ticker,'historical_ticker_reference':ref['observed_historical_symbol'],
   'issuer_cik':ref['issuer_cik'],'membership_candidate':bool(row.within_membership),'source_hard_excluded':bool(row.source_hard_excluded),
   'issuer_mapping_status':'primary_alias_and_SEC_entity_name_chain_supported' if reference else 'before_supported_alias_window_unresolved','price_series_identity_admitted':False,'source_price_basis':'adjusted_analytical_proxy_not_execution','forensic_mapping_not_predictor':True})
 pd.DataFrame(snapshots).to_csv(DATA/'dated_alias_monthly_snapshots.csv.gz',index=False,compression='gzip')
 primary=[
  {'symbol':'FB','registry_start':'2013-12-23','announcement':'2013-12-11','effective_text':'after close2013-12-20; next regular session2013-12-23','url':'https://press.spglobal.com/2013-12-11-Facebook-Set-to-Join-the-S-P-100-500-Alliance-Data-Systems-and-Mohawk-to-Join-the-S-P-500-Changes-to-the-S-P-MidCap-400-and-the-S-P-SmallCap-600','read':'opening announcement and Facebook addition; after-close boundary normalized to next session','status':'relevant_primary_text_read','agrees_with_registry':True},
  {'symbol':'TWTR','registry_start':'2018-06-07','announcement':'2018-06-06','effective_text':'prior to open2018-06-07','url':'https://www.sec.gov/Archives/edgar/data/1418091/000119312518189555/d604161dex991.htm','read':'paragraph confirming prior-open S&P500 additionJune7','status':'relevant_primary_text_read','agrees_with_registry':True},
  {'symbol':'TSLA','registry_start':'2020-12-21','announcement':'2020-11-30','effective_text':'prior to open2020-12-21','url':'https://press.spglobal.com/2020-11-30-S-P-Dow-Jones-Indices-Announces-Implementation-of-Teslas-Addition-to-S-P-500','read':'opening implementation paragraph','status':'relevant_primary_text_read','agrees_with_registry':True},
 ]
 dump(OUT/'primary_membership_boundary_checks.json',{'cases':primary,'global_boundaries_verified':False,'announcement_timing_not_propagated_to_other_intervals':True})
 issues=[
  {'symbol':'BHF','status':'confirmed_pre_regular_history_unsupported','primary_url':'https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2017-155','read':'NasdaqJuly11,2017 alert: BHFWV anticipatedJuly17, BHF regularwayAugust7; source10-K also confirms actualAugust7 regularway start','supporting_url':'https://www.sec.gov/Archives/edgar/data/1685040/000116760918000005/brighthouse-12312017x10k.htm','regular_way_from':'2017-08-07','decision':'Do not use pre2017-08-07 source history as BHFregular-way features. A future admitted reconstruction must reset feature warmup from validated beginning, not reuse preceding cents series. Remaining source identity still quarantined.'},
  {'symbol':'ADCT','status':'no_membership_price_overlap_and_current_issuer_IPO2020','primary_url':'https://ir.adctherapeutics.com/2020-05-14-ADC-Therapeutics-Announces-Pricing-of-Upsized-Initial-Public-Offering','read':'May14,2020 issuer IPO pricing release; SEC2021 annual report states IPOonNYSEinMay2020','supporting_url':'https://www.sec.gov/Archives/edgar/data/1771910/000177191022000004/adc-20211231.htm','decision':'Historical registry interval ends2007, recoveredsource begins2020. Exact string cannot recover that historical member; no automatic issuer correspondence.'},
  {'symbol':'AIV','status':'unexplained_adjusted_price_drop_quarantined','primary_url':'https://www.aimco.com/aimco-reports-year-end-2020-results/','read':'2020results opening separation paragraph: actual separationDecember15,2020','decision':'The recovered adjusted ratio0.09685onJuly6,2020 cannot be attributed to the December15 separation just because a spin-off exists. Needs independent source reconstruction; no ad-hoc10x correction.'},
  {'symbol':'ANTM','status':'registry_uses_retrospective_symbol_label','primary_url':'https://www.miaxglobal.com/sites/default/files/alert-files/WLP_NameSymbol_change_ANTM.pdf','read':'OCCmemo35702 November24,2014: underlyingWLP→ANTMeffectiveDecember3,2014','decision':'Registry labelANTMextendsbefore2014. It is an issuer-lineage label in those dates, not literal contemporaneous stock symbol. New monthly crosswalk explicitly usesWLPbeforeDecember3,2014.'},
 ]
 dump(OUT/'case_decisions.json',{'scope':'Objective identity/event/source diagnostics, not deletion based on model performance','cases':issues})
 flags=pd.read_csv(OUT/'price_review_flags.csv');q=pd.read_csv(OUT/'series_quality.csv')
 quality=[]
 for group in ['existing_eligible497','existing_hard_excluded2','recovered135']:
  source='recovered' if group=='recovered135' else 'existing'
  selection=q.panel_source.eq(source)
  if group=='existing_eligible497':selection&=~q.hard_excluded
  if group=='existing_hard_excluded2':selection&=q.hard_excluded
  sub=q[selection]
  quality.append({'group':group,'series':len(sub),**{c:int(sub[c].sum()) for c in ['rows','invalid_adjusted_rows','ohlc_structure_flags','large_adjusted_moves','extreme_adjusted_moves','basis_change_flags','membership_daily_rows']}})
 pd.DataFrame(quality).to_csv(OUT/'quality_by_admission_group.csv',index=False)
 dump(OUT/'identity_resolution_summary.json',{'fresh_SEC_submissions':6,'six_alias_CIK_chains_supported':True,'crosswalk_rows':len(rows),'monthly_alias_snapshots':len(snapshots),'three_primary_membership_starts_confirmed':3,
  'retrospectively_named_registry_label_example':'ANTMbefore2014-12-03 maps to contemporaneousWLP','quality_groups':quality,'models_fitted':0,'no_old_data_changes':True})
 print(json.dumps({'status':'identity_resolution_and_cases_completed','SEC_snapshots':6,'mapping_rows':len(rows),'monthly_snapshots':len(snapshots),'quality':quality}))


if __name__=='__main__':main()
