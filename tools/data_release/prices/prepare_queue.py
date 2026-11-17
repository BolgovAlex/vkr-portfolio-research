from pathlib import Path
import csv,json,hashlib
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'data/release_v1/prices';OUT.mkdir(parents=True,exist_ok=True)
aliases={'ABC':'COR','ANTM':'ELV','PKI':'RVTY','WLTW':'WTW','FB':'META','BF.B':'BF-B','BRK.B':'BRK-B','BLL':'BALL','NLOK':'GEN','FBHS':'FBIN','RE':'EG','GPS':'GAP','CTL':'LUMN','LB':'BBWI','HFC':'DINO','ADS':'BFH'}
quality=list(csv.DictReader((ROOT/'research/iterations/data_bottlenecks_20261117/series_quality.csv').open(encoding='utf8')))
universe=list(csv.DictReader((ROOT/'data/first_research_us/price_inputs/universe_20211231.csv').open(encoding='utf8')))
requested={x['ticker'] for x in quality}|{x['ticker'] for x in universe}
existing=json.loads((ROOT/'data/first_research_us/price_inputs/manifest.json').read_text(encoding='utf8'))
old_yahoo={x['ticker']:x for x in existing['instruments'] if x.get('source_kind')=='yahoo_chart'}
q=[]
for ticker in sorted(requested):
    provider=aliases.get(ticker,ticker)
    if ticker not in old_yahoo or ticker in aliases or ticker=='UA':
        q.append({'request_id':'daily_'+ticker,'ticker':ticker,'provider_symbol':provider,'kind':'daily','period1':1167609600,'period2':1640995200,'interval':'1d','alias_status':'requires_security_master_acceptance' if provider!=ticker and ticker not in ['BF.B','BRK.B'] else 'literal_or_punctuation_only'})
    q.append({'request_id':'events_'+ticker,'ticker':ticker,'provider_symbol':provider,'kind':'events_meta','period1':1167609600,'period2':1794960000,'interval':'3mo','alias_status':'requires_security_master_acceptance' if provider!=ticker and ticker not in ['BF.B','BRK.B'] else 'literal_or_punctuation_only'})
with (OUT/'request_queue.csv').open('w',newline='',encoding='utf8') as f:
    w=csv.DictWriter(f,fieldnames=list(q[0]));w.writeheader();w.writerows(q)
(OUT/'collection_plan.json').write_text(json.dumps({'scope':'Data only, no estimator fits; derived quotes restricted2007-2021; full event metadata through snapshot date for reverse source normalization only','symbols':len(requested),'daily_requests':sum(x['kind']=='daily' for x in q),'event_requests':sum(x['kind']=='events_meta' for x in q),'aliases':aliases,'future_prices':'Raw event-metadata responses may contain later aggregate price rows, which are never used in derived quote panels or outcome labels.','old_source_manifest_sha256':hashlib.sha256((ROOT/'data/first_research_us/price_inputs/manifest.json').read_bytes()).hexdigest()},indent=2)+'\n',encoding='utf8')
print('requests',len(q),'daily',sum(x['kind']=='daily' for x in q),'eventmeta',sum(x['kind']=='events_meta' for x in q))
