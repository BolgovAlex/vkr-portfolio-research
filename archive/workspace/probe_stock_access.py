from audit_data_access import run, START, END, ROOT
import urllib.parse,json,concurrent.futures
tickers=['AAPL','JPM','XOM','TWTR','ATVI']
jobs=[]
for ticker in tickers:
 url='https://query1.finance.yahoo.com/v8/finance/chart/'+ticker+'?'+urllib.parse.urlencode({'period1':START,'period2':END,'interval':'1d','events':'div,splits','includeAdjustedClose':'true'})
 jobs.append(('stock_probe_'+ticker,url,'yahoo'))
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:records=list(pool.map(run,jobs))
result={'date':'2026-11-12','purpose':'technical availability sample; named securities are not an approved research universe','selection':'three illustrative existing stocks and two historical acquired-company tickers; not exhaustive search for delisted securities','records':records}
(ROOT/'stock_access_probe.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps([{k:v for k,v in r.items() if k in ['id','status','rows','first_date','last_date','duplicate_dates','adjclose_missing','missing_by_field','error']} for r in records],ensure_ascii=False,indent=2))
