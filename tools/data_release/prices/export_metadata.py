from pathlib import Path
import json,csv
ROOT=Path(__file__).resolve().parents[3];OUT=ROOT/'data/release_v1/prices'
old=json.loads((ROOT/'data/first_research_us/price_inputs/manifest.json').read_text(encoding='utf8'))
rows=[]
keys=['symbol','longName','shortName','currency','instrumentType','firstTradeDate','exchangeName','fullExchangeName','exchangeTimezoneName']
for item in old['instruments']:
    source=item.get('source',{})
    if 'metadata' in source:
        rows.append({'requested_ticker':item['ticker'],'snapshot':'old_yahoo','raw_file':source.get('raw_file',''),**{k:source['metadata'].get(k) for k in keys}})
for p in sorted((OUT/'raw').glob('*.json')):
    if p.name.endswith('.request.json'):continue
    try:
        raw=json.loads(p.read_text(encoding='utf-8-sig'));m=raw['chart']['result'][0]['meta']
        rows.append({'requested_ticker':p.stem.split('_',1)[1],'snapshot':p.stem.split('_',1)[0],'raw_file':p.relative_to(ROOT).as_posix(),**{k:m.get(k) for k in keys}})
    except (ValueError,KeyError,TypeError,IndexError):pass
with (OUT/'provider_metadata.csv').open('w',newline='',encoding='utf8') as f:
    w=csv.DictWriter(f,fieldnames=['requested_ticker','snapshot','raw_file']+keys);w.writeheader();w.writerows(rows)
print('metadata',len(rows))
