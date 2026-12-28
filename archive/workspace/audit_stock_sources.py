from pathlib import Path
import urllib.request,urllib.parse,json,hashlib,csv,datetime,concurrent.futures,time,math,statistics

ROOT=Path(__file__).resolve().parent/'stock_data_audit';ROOT.mkdir(exist_ok=True)
MANIFEST=ROOT/'extended_manifest.json'
old=json.loads(MANIFEST.read_text(encoding='utf-8')) if MANIFEST.exists() else []
manifest={x['id']:x for x in old}
def get(name,url,timeout=25):
 path=ROOT/(name+'.json')
 if name in manifest and manifest[name]['status']=='downloaded' and path.exists():return json.loads(path.read_bytes())
 rec={'id':name,'url':url,'checked_on':'2026-11-12','status':'failed'}
 try:
  with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'}),timeout=timeout) as r:
   raw=r.read();rec.update(http_status=r.status,content_type=r.headers.get('content-type'))
  doc=json.loads(raw);path.write_bytes(raw);rec.update(status='downloaded',raw_file=path.name,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())
  manifest[name]=rec;return doc
 except Exception as exc:
  rec['error']=str(exc);manifest[name]=rec;return None

def yahoo(ticker,start='2007-01-01',label='pilot'):
 p1=int(datetime.datetime.fromisoformat(start).replace(tzinfo=datetime.timezone.utc).timestamp());p2=1767225600
 url='https://query1.finance.yahoo.com/v8/finance/chart/'+ticker+'?'+urllib.parse.urlencode({'period1':p1,'period2':p2,'interval':'1d','events':'div,splits','includeAdjustedClose':'true'})
 name=f'yahoo_{label}_{ticker}';doc=get(name,url)
 rec={'ticker':ticker,'source_id':name,'status':'unavailable'}
 if not doc or not doc.get('chart',{}).get('result'):return rec
 z=doc['chart']['result'][0];ts=z.get('timestamp',[]);quotes=z['indicators']['quote'][0];adj=z['indicators'].get('adjclose',[{}])[0].get('adjclose',[])
 dates=[datetime.datetime.fromtimestamp(t,datetime.timezone.utc).date().isoformat() for t in ts]
 rows=[{'date':date,**{k:quotes[k][i] for k in ['open','high','low','close','volume']},'adjclose':adj[i]} for i,date in enumerate(dates)]
 with (ROOT/(name+'.csv')).open('w',encoding='utf-8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=['date','open','high','low','close','volume','adjclose']);w.writeheader();w.writerows(rows)
 rec.update(status='available',rows=len(rows),start=dates[0],end=dates[-1],duplicates=len(dates)-len(set(dates)),missing={k:sum(r[k] is None for r in rows) for k in ['open','high','low','close','volume','adjclose']},nonpositive_prices=sum(r[k] is not None and (not math.isfinite(r[k]) or r[k]<=0) for r in rows for k in ['open','high','low','close','adjclose']),dividends=len(z.get('events',{}).get('dividends',{})),splits=len(z.get('events',{}).get('splits',{})),currency=z['meta'].get('currency'),instrument_type=z['meta'].get('instrumentType'),csv=name+'.csv')
 return rec

def nasdaq(ticker):
 name='nasdaq_full_'+ticker;url=f'https://api.nasdaq.com/api/quote/{ticker}/historical?assetclass=stocks&fromdate=2007-01-01&todate=2025-12-31&limit=5000'
 doc=get(name,url);rec={'ticker':ticker,'source_id':name,'status':'unavailable'}
 if not doc:return rec
 data=doc.get('data') or {}; rows=(data.get('tradesTable') or {}).get('rows') or []
 rec.update(response_status=doc.get('status'),total_records=data.get('totalRecords'),returned_rows=len(rows))
 if not rows:return rec
 parsed=[]
 for r in rows:
  v={'date':datetime.datetime.strptime(r['date'],'%m/%d/%Y').date().isoformat()}
  for k in ['open','high','low','close','volume']:
   val=r.get(k,'').replace('$','').replace(',','');v[k]=float(val) if val not in ('','--','N/A') else None
  parsed.append(v)
 parsed.sort(key=lambda r:r['date'])
 with (ROOT/(name+'.csv')).open('w',encoding='utf-8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=['date','open','high','low','close','volume']);w.writeheader();w.writerows(parsed)
 rec.update(status='available',start=parsed[0]['date'],end=parsed[-1]['date'],duplicates=len(parsed)-len({r['date'] for r in parsed}),csv=name+'.csv')
 return rec

def moex_history(ticker):
 records=[];start=0;total=None;pages=0
 while pages<120:
  name=f'moex_full_{ticker}_{start}'
  url=f'https://iss.moex.com/iss/history/engines/stock/markets/shares/securities/{ticker}.json?from=1995-01-01&till=2025-12-31&iss.meta=off&iss.only=history,history.cursor&start={start}&limit=100'
  doc=get(name,url)
  if doc is None:break
  block=doc.get('history',{});rows=block.get('data',[]);cols=block.get('columns',[])
  cur=doc.get('history.cursor',{}).get('data',[])
  if cur:total=cur[0][1]
  records.extend(dict(zip(cols,row)) for row in rows);pages+=1
  if not rows or (total is not None and len(records)>=total):break
  start+=len(rows);time.sleep(.05)
 if not records:return {'ticker':ticker,'status':'unavailable','pages':pages}
 with (ROOT/f'moex_{ticker}_all_boards.csv').open('w',newline='',encoding='utf-8') as f:
  w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
 boards={}
 for b in sorted({r['BOARDID'] for r in records}):
  rs=[r for r in records if r['BOARDID']==b];priced=[r for r in rs if r.get('CLOSE') is not None and r.get('VOLUME',0)>0]
  boards[b]={'rows':len(rs),'start':min(r['TRADEDATE'] for r in rs),'end':max(r['TRADEDATE'] for r in rs),'rows_with_close_and_volume':len(priced),'last_priced_date':max((r['TRADEDATE'] for r in priced),default=None),'last_close':priced[-1].get('CLOSE') if priced else None,'null_close':sum(r.get('CLOSE') is None for r in rs)}
 return {'ticker':ticker,'status':'available','rows_all_boards':len(records),'server_total':total,'all_pages_received':len(records)==total,'pages':pages,'start':min(r['TRADEDATE'] for r in records),'end':max(r['TRADEDATE'] for r in records),'distinct_dates':len({r['TRADEDATE'] for r in records}),'boards':boards,'csv':f'moex_{ticker}_all_boards.csv'}

def moex_candles(ticker):
 name='moex_'+ticker+'_daily_sample';url=f'https://iss.moex.com/iss/engines/stock/markets/shares/securities/{ticker}/candles.json?from=1995-01-01&till=2025-12-31&interval=24&iss.meta=off'
 doc=get(name,url);rows=(doc or {}).get('candles',{}).get('data',[]);cols=(doc or {}).get('candles',{}).get('columns',[])
 return {'ticker':ticker,'status':'available' if rows else 'unavailable','first_page_rows':len(rows),'first_row':dict(zip(cols,rows[0])) if rows else None,'note':'first page only; not full history'}

if __name__=='__main__':
 tickers=['AAPL','MSFT','JPM','BAC','XOM','CVX','JNJ','PFE','KO','WMT','CAT','DE']
 tasks=[('pilot',t,lambda t=t:yahoo(t)) for t in tickers]
 tasks += [('long_history',t,lambda t=t:yahoo(t,'1970-01-01','long')) for t in ['KO','JPM','MSFT']]
 tasks += [('nasdaq',t,lambda t=t:nasdaq(t)) for t in ['AAPL','MSFT','JPM','TWTR','ATVI','WBA']]
 tasks += [('moex_delisted',t,lambda t=t:moex_history(t)) for t in ['YUKO','URKA','TNBP']]
 tasks += [('moex_candle_sample',t,lambda t=t:moex_candles(t)) for t in ['SBER','LKOH']]
 output={k:[] for k in ['pilot','long_history','nasdaq','moex_delisted','moex_candle_sample']}
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  futures={pool.submit(fn):(kind,t) for kind,t,fn in tasks}
  for future in concurrent.futures.as_completed(futures):
   kind,t=futures[future]
   try:r=future.result()
   except Exception as exc:r={'ticker':t,'status':'failed','error':str(exc)}
   output[kind].append(r)
   MANIFEST.write_text(json.dumps(list(manifest.values()),ensure_ascii=False,indent=2),encoding='utf-8')
   (ROOT/'stock_sources_audit.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
   print(json.dumps({'kind':kind,'ticker':t,'status':r['status'],'rows':r.get('rows',r.get('rows_all_boards',r.get('returned_rows'))),'start':r.get('start'),'end':r.get('end')},ensure_ascii=False),flush=True)
