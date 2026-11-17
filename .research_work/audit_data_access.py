from pathlib import Path
import urllib.request, urllib.parse, json, hashlib, csv, io, zipfile, datetime, concurrent.futures

ROOT=Path(__file__).resolve().parent/'data_audit'
ROOT.mkdir(exist_ok=True)
ASOF='2026-11-12'
START=int(datetime.datetime(2007,1,1,tzinfo=datetime.timezone.utc).timestamp())
END=int(datetime.datetime(2026,1,1,tzinfo=datetime.timezone.utc).timestamp())
jobs=[]
for ticker in ['SPY','IWM','IEF']:
 url='https://query1.finance.yahoo.com/v8/finance/chart/'+ticker+'?'+urllib.parse.urlencode({'period1':START,'period2':END,'interval':'1d','events':'div,splits','includeAdjustedClose':'true'})
 jobs.append((f'yahoo_{ticker}',url,'yahoo'))
jobs.extend([
 ('stooq_SPY','https://stooq.com/q/d/l/?s=spy.us&i=d&d1=20070101&d2=20251231','csv'),
 ('french_12_monthly','https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/12_Industry_Portfolios_CSV.zip','french'),
 ('french_12_daily','https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/12_Industry_Portfolios_daily_CSV.zip','french'),
 ('french_factors_monthly','https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip','french'),
 ('fred_DTB3','https://fred.stlouisfed.org/graph/?g=1&id=DTB3&cosd=2007-01-01&coed=2025-12-31','unknown'),
])
def run(job):
 name,url,kind=job
 record={'id':name,'url':url,'checked_on':ASOF,'status':'failed'}
 try:
  req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0 (compatible; academic-data-availability-check/1.0)'})
  with urllib.request.urlopen(req,timeout=30) as r:
   content=r.read();record['http_status']=r.status;record['content_type']=r.headers.get('content-type','')
  ext={'yahoo':'json','french':'zip','csv':'csv'}.get(kind,'bin')
  filename=f'{name}.{ext}';(ROOT/filename).write_bytes(content)
  record.update(bytes=len(content),sha256=hashlib.sha256(content).hexdigest(),raw_file=filename)
  if kind=='yahoo':
   doc=json.loads(content); result=doc['chart']['result']
   if not result:raise ValueError(doc['chart'].get('error'))
   z=result[0];timestamps=z.get('timestamp',[]);q=z['indicators']['quote'][0];adj=z['indicators'].get('adjclose',[{}])[0].get('adjclose',[])
   dates=[datetime.datetime.fromtimestamp(v,datetime.timezone.utc).date().isoformat() for v in timestamps]
   record.update(status='downloaded',rows=len(dates),first_date=min(dates) if dates else None,last_date=max(dates) if dates else None,fields=list(q)+(['adjclose'] if adj else []),duplicate_dates=len(dates)-len(set(dates)),missing_by_field={k:sum(v is None for v in vals) for k,vals in q.items()},adjclose_missing=sum(v is None for v in adj),currency=z['meta'].get('currency'),timezone=z['meta'].get('exchangeTimezoneName'),dividend_events=len(z.get('events',{}).get('dividends',{})),split_events=len(z.get('events',{}).get('splits',{})))
   output=ROOT/f'{name}_sample.csv'
   with output.open('w',newline='',encoding='utf-8') as f:
    writer=csv.writer(f);writer.writerow(['date','open','high','low','close','volume','adjclose'])
    for i,date in enumerate(dates):writer.writerow([date]+[q.get(k,[None]*len(dates))[i] for k in ['open','high','low','close','volume']]+[adj[i] if adj else None])
   record['parsed_file']=output.name
  elif kind=='french':
   archive=zipfile.ZipFile(io.BytesIO(content));name0=archive.namelist()[0];text=archive.read(name0).decode('utf-8-sig')
   (ROOT/(name+'.txt')).write_text(text,encoding='utf-8')
   rows=list(csv.reader(io.StringIO(text)));date_rows=[r for r in rows if r and r[0].strip().isdigit() and len(r[0].strip()) in (6,8)]
   record.update(status='downloaded',archive_members=archive.namelist(),numeric_dated_rows=len(date_rows),first_dated_row=date_rows[0][0] if date_rows else None,last_dated_row=date_rows[-1][0] if date_rows else None,header_excerpt=text[:650])
  elif kind=='csv':
   text=content.decode('utf-8-sig');rows=list(csv.reader(io.StringIO(text)))
   if not rows or 'Date' not in rows[0]:raise ValueError('Not expected CSV: '+text[:200])
   record.update(status='downloaded',fields=rows[0],rows=len(rows)-1,first_date=rows[1][0],last_date=rows[-1][0])
  else:record.update(status='downloaded_unparsed')
 except Exception as e:record['error']=str(e)
 return record
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(run,jobs))
 (ROOT/'access_manifest.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
 for row in results:
  print(json.dumps({k:v for k,v in row.items() if k not in ['header_excerpt','url','sha256']},ensure_ascii=False))
