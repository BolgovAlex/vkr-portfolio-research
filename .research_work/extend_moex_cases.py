from audit_stock_sources import ROOT,MANIFEST,manifest,get,moex_history
import json,csv
result={'rnhs':moex_history('RNHS'),'security_info':{},'universe_snapshot':{}}
for ticker in ['TNBP','RNHS']:
 doc=get('moex_'+ticker+'_identity','https://iss.moex.com/iss/securities/'+ticker+'.json?iss.meta=off')
 block=(doc or {}).get('description',{});rows=[dict(zip(block.get('columns',[]),r)) for r in block.get('data',[])]
 result['security_info'][ticker]={r['name']:r['value'] for r in rows if r['name'] in ['SECID','ISIN','REGNUMBER','NAME','ISSUEDATE']}
rows=[];start=0;total=None
while start<3000:
 doc=get(f'moex_universe_20120110_{start}',f'https://iss.moex.com/iss/history/engines/stock/markets/shares/securities.json?date=2012-01-10&iss.meta=off&iss.only=history,history.cursor&start={start}&limit=100')
 if not doc:break
 b=doc.get('history',{});page=[dict(zip(b.get('columns',[]),r)) for r in b.get('data',[])]
 cur=doc.get('history.cursor',{}).get('data',[])
 if cur:total=cur[0][1]
 rows+=page
 if not page or (total is not None and len(rows)>=total):break
 start+=len(page)
if rows:
 with (ROOT/'moex_universe_20120110.csv').open('w',encoding='utf-8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 result['universe_snapshot']={'date':'2012-01-10','rows':len(rows),'server_total':total,'complete':len(rows)==total,'distinct_securities':len({r['SECID'] for r in rows}),'contains':{t:any(r['SECID']==t for r in rows) for t in ['SBER','URKA','TNBP','TNBPP']},'note':'shares market rows across boards, not yet restricted to common equities; historical snapshot not current symbol list'}
MANIFEST.write_text(json.dumps(list(manifest.values()),ensure_ascii=False,indent=2),encoding='utf-8')
(ROOT/'moex_case_extensions.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False,indent=2))
