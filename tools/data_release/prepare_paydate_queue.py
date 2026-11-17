from pathlib import Path
import csv,json
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'data/release_v1/dividends';RAW=OUT/'raw'
OUT.mkdir(parents=True,exist_ok=True);RAW.mkdir(exist_ok=True)
master=list(csv.DictReader((ROOT/'data/release_v1/identity/security_master.csv').open(encoding='utf8')))
queue=[];seen=set()
for row in master:
    if row['analytical_admitted']!='True':continue
    symbol=row['provider_symbol']
    if symbol in seen:continue
    seen.add(symbol)
    candidates=[ROOT/f'data/release_v1/prices/raw/events_{symbol}.json',ROOT/f'.research_work/first_research/prices/cache/yahoo/{row["source_symbol"]}.json']
    exchange=None
    for path in candidates:
        if not path.exists():continue
        try:
            raw=json.loads(path.read_text(encoding='utf8'))['chart']['result'][0]
            exchange=raw['meta'].get('exchangeName')
            break
        except (KeyError,TypeError,IndexError,json.JSONDecodeError):continue
    if exchange in {'NMS','NGM','NCM','NASDAQ'}:continue
    for site,url in [('digrin',f'https://www.digrin.com/stocks/detail/{symbol}/'),('dividendhistory',f'https://dividendhistory.org/payout/{symbol}/')]:
        queue.append({'symbol':symbol,'source_symbol':row['source_symbol'],'site':site,'url':url,'raw_file':str(RAW/f'{site}_{symbol.replace("/","_")}.html')})
path=OUT/'request_queue.csv'
with path.open('w',newline='',encoding='utf8') as f:
    writer=csv.DictWriter(f,fieldnames=list(queue[0]));writer.writeheader();writer.writerows(queue)
print(json.dumps({'symbols':len(queue)//2,'requests':len(queue),'path':str(path)}))
