from pathlib import Path
from decimal import Decimal as D
from datetime import datetime
import json,csv,hashlib
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'research/iterations/data_identity_20261117'
checks=[]
def check(name,ok):
 assert ok,name
 checks.append(name)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads((ROOT/p).read_text(encoding='utf8'))
events=[json.loads(x) for x in (ROOT/'data/validated_pilot/events.jsonl').read_text(encoding='utf8').splitlines()]
sp=next(x for x in events if x['type']=='spinoff')
check('parent_not_multiplied',sp['parent_quantity_multiplier']=='1')
check('VTRS_separate',sp['child_id']!=sp['parent_id'])
entitlement=D('100')*D(sp['ratio_exact'])
check('entitlement',entitlement==D('12.4078884900'))
check('whole_and_fraction',int(entitlement)==12 and entitlement-D(12)==D('.4078884900'))
check('unknown_cash_not_zero',sp['fractional_cash_amount'] is None)
check('unknown_delivery_not_invented',sp['broker_delivery_date'] is None)
check('exact_ratio_after_trade_date',sp['exact_decision_available_from_conservative']>'2020-11-17' and not sp['forecast_input_on_ex_date_admitted'])
div=next(x for x in events if x['id']=='aapl_cash_aug2020')
split=next(x for x in events if x['type']=='split')
check('split_effective_separate_from_legal_date',split['trading_effective_date']=='2020-08-31' and split['legal_date']=='2020-08-28')
check('dividend_units',D(100)*D(div['amount_nominal_usd'])==D(100)*D(split['ratio'])*D('.205')==D(82))
rows=list(csv.DictReader((ROOT/'data/validated_pilot/prices_candidate.csv').open(encoding='utf8')))
check('257_price_rows',len(rows)==257)
check('date_bounds',all('2020-07-01'<=x['date']<='2020-12-15' for x in rows))
check('all_execution_denied',all(x['executable']=='False' and x['basis']=='provider_historical_basis_unadmitted' for x in rows))
raw={}
for path in {r['source_path'] for r in rows}:
 data=read(path)
 raw[path]={datetime.strptime(x['date'],'%m/%d/%Y').date().isoformat():x for x in data['data']['tradesTable']['rows']}
for x in rows:
 original=raw[x['source_path']][x['date']]
 check('source_ohlc:'+x['ticker']+':'+x['date'],all(D(x[k])==D(original[k].replace('$','').replace(',','')) for k in ['open','high','low','close']))
comparisons=list(csv.DictReader((ROOT/'research/iterations/i2_data_20261117/provider_price_comparison.csv').open(encoding='utf8')))
check('provider_ratio_arithmetic',all(abs(D(x['ratio'])-D(x['nasdaq_close'])/D(x['yahoo_close']))<D('1e-24') for x in comparisons))
pfe13=next(x for x in comparisons if x['ticker']=='PFE' and x['date']=='2020-11-13')
check('pre_spin_disagreement_not_small_rounding',abs(D(pfe13['ratio'])-1)>D('.03'))
post=[x for x in comparisons if x['ticker']=='PFE' and x['date']>='2020-11-17']
check('post_spin_numerical_agreement',all(abs(D(x['nasdaq_close'])-D(x['yahoo_close']))<D('.0001') for x in post))
for x in read('data/validated_pilot/manifest.json')['files']:
 check('manifest:'+x['path'],sha(ROOT/x['path'])==x['sha256'])
check('nominal_data_not_admitted',read('research/data_admission.json')['nominal_backtest_allowed'] is False)
review={'status':'passed_partial_admission_review','checks':len(checks),'checks_passed':checks,'models_fitted':0,
 'source_reconciliation':{'PFE_20201113_ratio':pfe13['ratio'],'not_interpreted_as_proven_adjustment_factor':True},
 'findings':[{'priority':'P2','subject':'AAPL raw input snapshot provenance','detail':'Candidate rows cite .research_work/stock_data_audit/nasdaq_full_AAPL.json, but the new validated_pilot manifest only hashes files under its own folder. Include the AAPL full snapshot hash in source_register or a separate input manifest.'},{'priority':'P2','subject':'AAPL ex-date source trace','detail':'The event availability string cites Nasdaq2020-08-06 notice, but source_register currently contains only Apple dividend-history URL for this event. Register the actual notice URL or explicitly mark the ex-date provenance pending.'}],
 'decision':'Canonical event arithmetic and quarantine policies pass. I2 nominal-data acceptance remains incomplete; provider price agreement and arithmetic do not prove nominal trade units or actual broker cash/delivery.',
 'scope':'Separate arithmetic/raw-source recomputation and code inspection; no verification of unprovided broker CIL statements or all primary-source documents.',
 'reviewed_builder_sha256':sha(ROOT/'tools/build_event_admission.py'),
 'reviewed_source_register_sha256':sha(ROOT/'research/iterations/i2_data_20261117/source_register.json'),
 'reviewed_data_admission_sha256':sha(ROOT/'research/data_admission.json'),
 'code_sha256':sha(Path(__file__))}
(OUT/'i2_independent_review.json').write_text(json.dumps(review,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({'status':review['status'],'checks':len(checks),'findings':len(review['findings'])}))
