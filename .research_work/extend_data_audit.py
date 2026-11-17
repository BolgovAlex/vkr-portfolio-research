from audit_data_access import ROOT, START, END, run
import json, csv, urllib.parse, concurrent.futures, math

manifest=json.loads((ROOT/'access_manifest.json').read_text(encoding='utf-8'))
extended_path=ROOT/'extended_access_manifest.json'
previous_extra=json.loads(extended_path.read_text(encoding='utf-8')) if extended_path.exists() else []
manifest+=previous_extra
tickers=['SPY','IWM','QQQ','EFA','EEM','IEF','TLT','TIP','LQD','GLD','VNQ','DBC']
jobs=[]
for ticker in tickers:
 if any(x['id']=='yahoo_'+ticker and x['status']=='downloaded' for x in manifest):continue
 url='https://query1.finance.yahoo.com/v8/finance/chart/'+ticker+'?'+urllib.parse.urlencode({'period1':START,'period2':END,'interval':'1d','events':'div,splits','includeAdjustedClose':'true'})
 jobs.append(('yahoo_'+ticker,url,'yahoo'))
if not any(x['id']=='french_factors_daily' and x['status']=='downloaded' for x in manifest):
 jobs.append(('french_factors_daily','https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_daily_CSV.zip','french'))
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:extra=list(pool.map(run,jobs))
(ROOT/'extended_access_manifest.json').write_text(json.dumps(previous_extra+extra,indent=2,ensure_ascii=False),encoding='utf-8')
all_records=manifest+extra
audit={'audit_date':'2026-11-12','scope':'availability and data quality only; no strategy fitting or performance analysis','etfs':[],'french':[]}
date_sets=[]
for ticker in tickers:
 rec=next((r for r in all_records if r['id']=='yahoo_'+ticker and r['status']=='downloaded'),None)
 if rec is None:
  audit['etfs'].append({'ticker':ticker,'status':'unavailable'});continue
 rows=list(csv.DictReader((ROOT/rec['parsed_file']).open(encoding='utf-8')))
 dates=[r['date'] for r in rows];date_sets.append(set(dates))
 problems={'nonfinite_or_nonpositive_prices':0,'ohlc_outside_high_low':0,'negative_volume':0}
 for row in rows:
  vals={k:float(row[k]) for k in ['open','high','low','close','adjclose','volume']}
  problems['nonfinite_or_nonpositive_prices']+=sum(not math.isfinite(vals[k]) or vals[k]<=0 for k in ['open','high','low','close','adjclose'])
  problems['ohlc_outside_high_low']+=int(vals['low']>min(vals['open'],vals['close'])+1e-5 or vals['high']<max(vals['open'],vals['close'])-1e-5 or vals['high']<vals['low'])
  problems['negative_volume']+=int(vals['volume']<0)
 audit['etfs'].append({k:rec[k] for k in ['rows','first_date','last_date','duplicate_dates','adjclose_missing','missing_by_field','dividend_events','split_events','currency']}|{'ticker':ticker,'status':'downloaded','quality_checks':problems,'sorted_dates':dates==sorted(dates)})
audit['common_dates']=len(set.intersection(*date_sets)) if len(date_sets)==len(tickers) else None
audit['union_dates']=len(set.union(*date_sets)) if date_sets else 0
audit['total_etf_rows']=sum(x.get('rows',0) for x in audit['etfs'])
for name,ndigits in [('french_12_monthly',6),('french_12_daily',8),('french_factors_monthly',6),('french_factors_daily',8)]:
 path=ROOT/(name+'.txt')
 if not path.exists():continue
 lines=[r for r in csv.reader(path.open(encoding='utf-8')) if r]
 start=next(i for i,r in enumerate(lines) if r and r[0].strip().isdigit() and len(r[0].strip())==ndigits)
 header=[v.strip() for v in lines[start-1]];selected=[]
 for row in lines[start:]:
  if not row or not row[0].strip().isdigit() or len(row[0].strip())!=ndigits:break
  selected.append([v.strip() for v in row])
 missing=sum(float(v) in (-99.99,-999) for row in selected for v in row[1:])
 dates=[row[0] for row in selected]
 with (ROOT/(name+'_first_block.csv')).open('w',encoding='utf-8',newline='') as f:
  w=csv.writer(f);w.writerow(['date']+header[1:]);w.writerows(selected)
 audit['french'].append({'dataset':name,'block':'value weighted returns' if '12_' in name else 'factors and RF','rows':len(selected),'columns':header[1:],'first_date':dates[0],'last_date':dates[-1],'duplicate_dates':len(dates)-len(set(dates)),'missing_sentinels':missing,'units':'percent, divide by 100 before portfolio arithmetic','selected_2007_2025_rows':sum('20070101'<=d+'01'*(ndigits==6)<='20251231' for d in dates)})
(ROOT/'quality_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'common_dates':audit['common_dates'],'total_etf_rows':audit['total_etf_rows'],'etf_errors':{r['ticker']:r['quality_checks'] for r in audit['etfs'] if r.get('status')=='downloaded' and any(r['quality_checks'].values())},'french':audit['french']},ensure_ascii=False,indent=2))
