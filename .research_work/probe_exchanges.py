from pathlib import Path
import urllib.request,urllib.parse,json,hashlib,concurrent.futures,datetime
ROOT=Path(__file__).resolve().parent/'stock_data_audit';ROOT.mkdir(exist_ok=True)
jobs=[]
for ticker in ['SBER','YUKO','URKA','TNBP','TNBPP','VTBR']:
 jobs.append(('moex_'+ticker+'_info','https://iss.moex.com/iss/securities/'+ticker+'.json?iss.meta=off'))
 jobs.append(('moex_'+ticker+'_history','https://iss.moex.com/iss/history/engines/stock/markets/shares/securities/'+ticker+'.json?from=1995-01-01&till=2025-12-31&iss.meta=off&iss.only=history,history.cursor&limit=100'))
jobs.append(('moex_SBER_candles','https://iss.moex.com/iss/engines/stock/markets/shares/securities/SBER/candles.json?from=1995-01-01&till=2025-12-31&interval=24&iss.meta=off'))
jobs.append(('nasdaq_AAPL_history','https://api.nasdaq.com/api/quote/AAPL/historical?assetclass=stocks&fromdate=2007-01-01&todate=2025-12-31&limit=10'))
jobs.append(('moex_YUKO_dividends','https://iss.moex.com/iss/securities/YUKO/dividends.json?iss.meta=off'))
def fetch(job):
 name,url=job; rec={'id':name,'url':url,'checked_on':'2026-11-12','status':'failed'}
 cached=ROOT/(name+'.json')
 try:
  req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'})
  with urllib.request.urlopen(req,timeout=18) as r:raw=r.read();rec.update(http_status=r.status,content_type=r.headers.get('content-type'))
  cached.write_bytes(raw);rec.update(bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),raw_file=cached.name)
  doc=json.loads(raw);rec['status']='downloaded'
  if name.startswith('moex_'):
   rec['blocks']={k:{'columns':v.get('columns'), 'row_count':len(v.get('data',[])), 'first_rows':v.get('data',[])[:3]} for k,v in doc.items() if isinstance(v,dict)}
  else:rec['sample']=doc
 except Exception as e:rec['error']=str(e)
 return rec
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:records=list(pool.map(fetch,jobs))
 (ROOT/'exchange_probe_manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
 for r in records:
  print(json.dumps({k:v for k,v in r.items() if k in ['id','status','error','blocks','sample']},ensure_ascii=False))
