from pathlib import Path
import json,csv,hashlib,datetime,math,statistics

W=Path(__file__).resolve().parent; RAW=W/'stock_data_audit'; OUT=W.parent/'data'/'pilot_us_stocks';OUT.mkdir(parents=True,exist_ok=True)
audit=json.loads((RAW/'stock_sources_audit.json').read_text(encoding='utf-8'))
manifest=json.loads((RAW/'extended_manifest.json').read_text(encoding='utf-8'))
for m in manifest:
 if m['status']=='downloaded':assert hashlib.sha256((RAW/m['raw_file']).read_bytes()).hexdigest()==m['sha256'],m['id']
groups={'AAPL':'технологии','MSFT':'технологии','JPM':'банки','BAC':'банки','XOM':'энергетика','CVX':'энергетика','JNJ':'здравоохранение','PFE':'здравоохранение','KO':'потребительские компании','WMT':'потребительские компании','CAT':'промышленность','DE':'промышленность'}
prices=[];events=[];date_sets=[];qa=[]
for ticker in groups:
 r=next(x for x in audit['pilot'] if x['ticker']==ticker)
 assert r['status']=='available' and r['rows']==4780
 rows=list(csv.DictReader((RAW/r['csv']).open(encoding='utf-8',newline='')))
 dates=[x['date'] for x in rows];date_sets.append(set(dates));violations=0
 doc=json.loads((RAW/(r['source_id']+'.json')).read_bytes())['chart']['result'][0]
 q=doc['indicators']['quote'][0];adj=doc['indicators']['adjclose'][0]['adjclose']
 for i,row in enumerate(rows):
  vals={k:float(row[k]) for k in ['open','high','low','close','volume','adjclose']}
  assert all(math.isfinite(v) for v in vals.values())
  for k in ['open','high','low','close','volume']:assert vals[k]==q[k][i]
  assert vals['adjclose']==adj[i]
  violations+=int(vals['low']>min(vals['open'],vals['close'])+1e-5 or vals['high']<max(vals['open'],vals['close'])-1e-5)
  prices.append({'date':row['date'],'ticker':ticker,**vals})
 for typ in ['dividends','splits']:
  for ev in doc.get('events',{}).get(typ,{}).values():
   events.append({'ticker':ticker,'event_type':typ,'date':datetime.datetime.fromtimestamp(ev['date'],datetime.timezone.utc).date().isoformat(),'provider_fields':ev,'source_id':r['source_id']})
 qa.append({'ticker':ticker,'rows':len(rows),'ohlc_violations':violations,'missing':sum(r['missing'].values()),'duplicates':r['duplicates'],'dividends':r['dividends'],'splits':r['splits']})
assert len(set.intersection(*date_sets))==4780
prices.sort(key=lambda r:(r['date'],r['ticker']))
with (OUT/'prices_daily.csv').open('w',encoding='utf-8',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(prices[0]));w.writeheader();w.writerows(prices)
(OUT/'corporate_actions.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in sorted(events,key=lambda r:(r['date'],r['ticker'],r['event_type']))),encoding='utf-8')
for freq,nd in [('daily',8),('monthly',6)]:
 src=W/'data_audit'/('french_factors_'+freq+'_first_block.csv')
 rows=list(csv.DictReader(src.open(encoding='utf-8',newline='')))
 selected=[{'date':r['date'],'rf_percent':r['RF']} for r in rows if '200701'<=r['date'][:6]<='202512']
 with (OUT/('rf_'+freq+'_percent.csv')).open('w',encoding='utf-8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=['date','rf_percent']);w.writeheader();w.writerows(selected)

cross=[]
for ticker in ['AAPL','MSFT','JPM']:
 yr={r['date']:r['close'] for r in prices if r['ticker']==ticker}
 ns=list(csv.DictReader((RAW/('nasdaq_full_'+ticker+'.csv')).open(encoding='utf-8',newline='')))
 diffs=[abs(float(r['close'])-yr[r['date']]) for r in ns if r['date']>='2025-01-01' and r['date'] in yr]
 cross.append({'ticker':ticker,'period':'2025','compared_dates':len(diffs),'close_differences_over_one_cent':sum(d>.01001 for d in diffs),'max_absolute_close_difference_usd':max(diffs),'note':'close-price agreement only; providers may share upstream feeds, independence not established'})

universe={'status':'proposed fixed universe for first controlled experiment, not supervisor-approved','selection_date':'2026-11-12','selection_basis':'two illustrative existing stocks in each of six broad groups; no strategy performance was used; retrospective survivor selection remains','tickers':list(groups),'groups':groups,'group_note':'manual broad grouping for pilot, not historical GICS or a point-in-time classification dataset','date_from':'2007-01-03','date_to':'2025-12-31','currency':'USD','etf_allocation':'none in first experiment; optional small index ETF sleeve later','disallowed_claim':'does not represent all equities or an unbiased historical stock-selection strategy'}
(OUT/'universe.json').write_text(json.dumps(universe,ensure_ascii=False,indent=2),encoding='utf-8')
quality={'rows':len(prices),'tickers':len(groups),'common_dates':4780,'by_ticker':qa,'events':len(events),'nasdaq_crosscheck':cross,'source_integrity_files_checked':sum(r['status']=='downloaded' for r in manifest),'stage':'schema and extraction checks; no forecasting or strategy evaluation','corporate_action_limit':'Events are provider observations. Ex/payment dates, spinoffs and adjustment conventions need targeted validation before executable backtest.'}
(OUT/'quality.json').write_text(json.dumps(quality,ensure_ascii=False,indent=2),encoding='utf-8')
files=[]
for path in sorted(OUT.iterdir()):
 if path.is_file() and path.name!='manifest.json':files.append({'file':path.name,'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
(OUT/'manifest.json').write_text(json.dumps({'checked_on':'2026-11-12','files':files,'sources':['../../.research_work/stock_data_audit/extended_manifest.json','../../.research_work/data_audit/access_manifest.json','../../.research_work/data_audit/extended_access_manifest.json'],'daily_return_convention':'Analytical total-return proxy uses ratios of adjclose. Do not add dividends again. Trade execution requires separately validated raw/split-adjusted price and cash-flow conventions.','units':'OHLC/adjclose in USD; RF in percent, divide by 100; volume in provider units'},ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'rows':quality['rows'],'events':quality['events'],'ohlc_violations':sum(x['ohlc_violations'] for x in qa),'raw_files_verified':quality['source_integrity_files_checked'],'crosscheck':cross},ensure_ascii=False,indent=2))
