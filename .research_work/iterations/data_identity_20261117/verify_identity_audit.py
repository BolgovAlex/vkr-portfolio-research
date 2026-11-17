from pathlib import Path
import csv, gzip, hashlib, json
from collections import Counter, defaultdict
from datetime import date

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/data_identity_20261117'
def rows(p):
 op=gzip.open if p.suffix=='.gz' else open
 with op(p,'rt',encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
checks=[]
def check(name,condition):
 assert condition,name
 checks.append(name)
config=json.loads((OUT/'study_config.json').read_text(encoding='utf8'))
for p,h in config['source_sha256'].items():check('input_hash:'+p,sha(ROOT/p)==h)
registry=rows(ROOT/'.research_work/sp500_intervals_received.csv')
pricekeys=defaultdict(set)
for row in rows(ROOT/'data/first_research_us/price_inputs/prices_daily.csv.gz'):pricekeys[row['ticker']].add(row['date'])
newkeys=defaultdict(set);newrows=rows(OUT/'additional_historical_prices.csv.gz')
for row in newrows:
 assert row['date'] not in newkeys[row['ticker']],row
 assert '2007-01-01'<=row['date']<='2021-12-31'
 assert row['ticker'] not in pricekeys
 assert float(row['adjclose'])>0
 newkeys[row['ticker']].add(row['date'])
check('new_rows_unique_bounded_separate',True)
for snap in rows(OUT/'coverage_by_month.csv'):
 day=snap['snapshot_date']
 expected={r['ticker'] for r in registry if r['start_date']<=day and (not r['end_date'] or day<r['end_date'])}
 old={t for t in expected if day in pricekeys[t]}
 new={t for t in expected if day in newkeys[t]}
 check('monthly_membership:'+snap['month'],len(expected)==int(snap['unique_expected_symbols']) and len(old)==int(snap['same_symbol_existing_price_cells']) and len(new)==int(snap['additional_unverified_price_cells']) and len(old|new)==int(snap['combined_literal_candidate_cells']))
missing=rows(OUT/'missing_label_cases.csv')
check('22_missing_labels',len(missing)==22)
for row in missing:
 t=row['ticker'];end=row['expected_global_month_end'];month=row['expected_next_month']
 observed=[d for d in pricekeys[t] if d[:7]==month]
 check('missing_endpoint:'+t+':'+row['signal_date'],end not in pricekeys[t] and len(observed)==int(row['observations_next_month']) and max(observed)==row['last_observation_next_month'])
census=rows(OUT/'historical_symbol_census.csv')
summary=json.loads((OUT/'summary.json').read_text(encoding='utf8'))
newkeys={t:values for t,values in newkeys.items() if values}
check('census_counts',len(census)==845 and len(newkeys)==135 and len(newrows)==414394)
check('census_original_boundaries',all(row['has_existing_series']==str(bool(pricekeys.get(row['ticker']))) for row in census))
manifest=json.loads((OUT/'run_manifest.json').read_text(encoding='utf8'))
for entry in manifest['files']:check('output_hash:'+entry['path'],sha(ROOT/entry['path'])==entry['sha256'])
result={'status':'passed','checks':len(checks),'models_fitted':0,'method':'Separate standard-library recomputation from saved inputs; no import of audit implementation','summary':{'historical_symbols':len(census),'additional_series':len(newkeys),'additional_rows':len(newrows),'missing_endpoint_cases':len(missing)},'checks_passed':checks,'code_sha256':sha(Path(__file__))}
(OUT/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({'status':'passed','checks':len(checks)}))
