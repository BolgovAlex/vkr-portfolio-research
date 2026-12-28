"""Independent streaming reconstruction; does not import study/identity code."""
from pathlib import Path
import csv,gzip,json,hashlib,math
from collections import defaultdict
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/data_bottlenecks_20261117'
DATA=ROOT/'data/iterations/data_bottlenecks_20261117'


def rows(path):
 with (gzip.open(path,'rt',encoding='utf8',newline='') if str(path).endswith('.gz') else path.open(encoding='utf8',newline='')) as f:
  yield from csv.DictReader(f)


def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()


def main():
 summary=json.loads((OUT/'summary.json').read_text(encoding='utf8'))
 ints=defaultdict(list)
 for row in rows(ROOT/'.research_work/sp500_intervals_received.csv'):
  ints[row['ticker']].append((row['start_date'],row['end_date'] or '2100-01-01'))
 within=lambda t,d:any(a<=d<b for a,b in ints[t])
 months=list(rows(OUT/'restricted_coverage_by_month.csv'));days={x['date'] for x in months}
 nextday={x['date']:(months[i+1]['date'] if i+1<len(months) else '') for i,x in enumerate(months)}
 data={};quality={};total=0
 for source,path in [('existing',ROOT/'data/first_research_us/price_inputs/prices_daily.csv.gz'),('recovered',ROOT/'research/iterations/data_identity_20261117/additional_historical_prices.csv.gz')]:
  for row in rows(path):
   t,d=row['ticker'],row['date'];total+=1
   q=quality.setdefault(t,{'rows':0,'first_date':d,'last_date':'','membership_daily_rows':0,'ohlc_structure_flags':0,'extreme_adjusted_moves':0,'large_adjusted_moves':0,'basis_change_flags':0,'previous_adj':None,'previous_close':None,'source':source})
   assert d>q['last_date'],('date ordering or duplicate',t,d)
   assert source==q['source']
   q['rows']+=1;q['last_date']=d;q['membership_daily_rows']+=within(t,d)
   o,h,l,c,a=[float(row[k]) for k in ['open','high','low','close','adjclose']]
   assert a>0 and math.isfinite(a)
   bad=not all(math.isfinite(v) and v>0 for v in [o,h,l,c]) or l>h+1e-6 or o<l-1e-6 or o>h+1e-6 or c<l-1e-6 or c>h+1e-6
   q['ohlc_structure_flags']+=bad
   if q['previous_adj'] is not None:
    gross=a/q['previous_adj'];cgross=c/q['previous_close']
    q['large_adjusted_moves']+=abs(gross-1)>.5
    q['extreme_adjusted_moves']+=not .2<=gross<=3
    q['basis_change_flags']+=abs(math.log(cgross/gross))>.15
   q['previous_adj']=a;q['previous_close']=c
   if d in days:
    assert (t,d) not in data;data[(t,d)]={'adj':a,'source':source}
 assert total==summary['sources']['daily_rows']
 assert len(quality)==634 and len(data)==summary['all_price_month_end_cells']
 for row in rows(OUT/'series_quality.csv'):
  q=quality[row['ticker']]
  for key in ['rows','membership_daily_rows','ohlc_structure_flags','extreme_adjusted_moves','large_adjusted_moves','basis_change_flags']:
   assert int(row[key])==q[key],(row['ticker'],key,row[key],q[key])
  assert row['first_date']==q['first_date'] and row['last_date']==q['last_date']
 restricted=set();known=0
 for row in rows(DATA/'all_month_end_candidates.csv.gz'):
  key=(row['ticker'],row['date']);assert key in data
  membership=within(*key);admitted=membership and key[0] not in {'CTRA','FB'}
  assert (row['within_membership']=='True')==membership
  assert (row['analysis_candidate']=='True')==admitted
  assert row['identity_admitted_for_backtest']=='False' and row['price_basis_admitted_for_execution']=='False'
  assert math.isclose(float(row['adjclose']),data[key]['adj'],rel_tol=1e-14)
  future=(key[0],nextday[key[1]])
  assert (row['next_endpoint_known']=='True')==(future in data)
  if future in data:
   expected=data[future]['adj']/data[key]['adj']-1
   assert math.isclose(float(row['next_month_return_proxy']),expected,rel_tol=1e-11,abs_tol=1e-13)
  if admitted:restricted.add(key);known+=future in data
 actual={(r['ticker'],r['date']) for r in rows(DATA/'restricted_historical_monthly_candidates.csv.gz')}
 assert actual==restricted and len(restricted)==73756 and known==73244
 outside=complete=original=0
 for row in rows(ROOT/'research/first_research/runs/forecast_pilot_20261117_r2_01/prepared_panel.csv.gz'):
  original+=1;ok=within(row['instrument_id'].split(':',1)[1],row['signal_date'][:10]);outside+=not ok
  complete+=(not ok and row['market_features_complete']=='True')
 assert original==83280 and outside==19488 and complete==16836
 source=json.loads((OUT/'identity_source_register.json').read_text(encoding='utf8'))
 assert len(source['SEC_responses'])==6
 for entry in source['SEC_responses']:
  assert digest(ROOT/entry['path'])==entry['sha256']
  d=json.loads((ROOT/entry['path']).read_text(encoding='utf8'));assert d['name']==entry['name']
 snapshot=list(rows(DATA/'dated_alias_monthly_snapshots.csv.gz'))
 assert len(snapshot)==422
 for row in snapshot:
  if row['registry_label']=='ANTM' and row['signal_date']<'2014-12-03':assert row['historical_ticker_reference']=='WLP'
  if row['registry_label']=='VIAC' and row['historical_ticker_reference']!='unresolved_previous_symbol':assert row['issuer_cik']=='0000813828'
  assert row['price_series_identity_admitted']=='False'
 for file,h in json.loads((OUT/'study_config.json').read_text(encoding='utf8'))['input_hashes'].items():assert digest(ROOT/file)==h
 result={'status':'passed','source_rows_streamed':total,'series_quality_records_recomputed':len(quality),'month_end_cells_recomputed':len(data),
  'restricted_keys_reconstructed':len(restricted),'known_labels_recomputed':known,'old_panel_membership_recomputed':original,'SEC_source_hashes_checked':6,
  'alias_monthly_snapshots_checked':len(snapshot),'original_input_hashes_unchanged':True,'fit_performed':False,
  'limits':'Internal consistency and source arithmetic, not global first-vintage/security identity or nominal execution certification.'}
 (OUT/'verification.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
 print(json.dumps(result))


if __name__=='__main__':main()
