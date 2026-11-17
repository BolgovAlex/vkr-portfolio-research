from pathlib import Path
import csv,json
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'data/release_v1/prices'
old=json.loads((ROOT/'data/first_research_us/price_inputs/manifest.json').read_text(encoding='utf8'))
eligible={x['ticker']:x['source']['metadata']['symbol'] for x in old['instruments'] if x.get('source_kind')=='yahoo_chart'}
for p in (OUT/'raw').glob('daily_*.json'):
    if p.name.endswith('.request.json'):continue
    try:
        a=json.loads(p.read_text(encoding='utf8'))['chart']['result'][0]
        if a['meta'].get('currency')=='USD' and a['meta'].get('instrumentType')=='EQUITY' and a.get('timestamp'):
            eligible[p.stem[6:]]=a['meta']['symbol']
    except (ValueError,TypeError,KeyError,IndexError):pass
q=[{'request_id':'future_'+t,'ticker':t,'provider_symbol':s,'kind':'future_event_metadata','period1':1640995200,'period2':1794960000,'interval':'1d','alias_status':'whole_series_lookup_not_automatic_identity_admission'} for t,s in sorted(eligible.items())]
with (OUT/'request_queue_future.csv').open('w',newline='',encoding='utf8') as f:
    w=csv.DictWriter(f,fieldnames=list(q[0]));w.writeheader();w.writerows(q)
print('future precise event metadata requests',len(q))
