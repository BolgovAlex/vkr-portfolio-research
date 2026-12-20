#!/usr/bin/env python3
"""One bounded Nasdaq-history probe per remaining ticker, with silent row filtering."""
import argparse
import concurrent.futures
import csv
import datetime as dt
import hashlib
import json
from pathlib import Path
import socket
import urllib.error
import urllib.request

from safe_filter import filter_rows

HERE=Path(__file__).resolve().parent
QUEUE_SHA='39bbeb0c0f16494ffaacc4c2f2c86285cd2c80d915a7afe886846926d7e39eb5'
PRIORITY={'DG','BR','ATO','AJG'}


def queue():
    data=(HERE/'queue.csv').read_bytes()
    if hashlib.sha256(data).hexdigest()!=QUEUE_SHA:
        raise ValueError('queue hash')
    with (HERE/'queue.csv').open(newline='',encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    if len(rows)!=30 or len({(r['security_id'],r['ex_date']) for r in rows})!=30:
        raise ValueError('queue keys')
    return rows


def iso(value):
    try:
        return dt.datetime.strptime(value,'%m/%d/%Y').date().isoformat()
    except (ValueError,TypeError):
        return None


def one(symbol,events,timeout):
    now=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
    url='https://api.nasdaq.com/api/quote/'+symbol+'/dividends?assetclass=stocks&limit=5000'
    receipt={'symbol':symbol,'url':url,'observed_utc':now,'state':'UNAVAILABLE','http_status':'UNKNOWN',
             'source_sha256':'UNKNOWN','source_bytes':0,'discarded_source_rows':0,'accepted_fact_rows':0,
             'identity_note':'TICKER_REQUEST_ONLY_CUSIP_CLASS_NEED_INDEPENDENT_MATCH','error':'UNKNOWN','facts':[]}
    try:
        req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0 research source verification','Accept':'application/json','Origin':'https://www.nasdaq.com'})
        with urllib.request.urlopen(req,timeout=timeout) as response:
            raw=response.read()
            receipt['http_status']=response.status
        receipt['source_sha256']=hashlib.sha256(raw).hexdigest();receipt['source_bytes']=len(raw)
        parsed=json.loads(raw)
        table=parsed.get('data',{}).get('dividends',{}).get('rows')
        if not isinstance(table,list):
            receipt['error']='NO_DIVIDEND_ROW_TABLE'
            return receipt
        target={e['ex_date']:e for e in events}
        allowed={(e['security_id'],e['ex_date']):{'symbol':symbol,'security_class':'COMMON'} for e in events}
        candidates=[];discarded=0
        for item in table:
            if not isinstance(item,dict):
                discarded+=1;continue
            date=iso(item.get('exOrEffDate'))
            if date not in target or item.get('type')!='Cash':
                discarded+=1;continue
            event=target[date]
            for field,name in [('ex','exOrEffDate'),('record','recordDate'),('payable','paymentDate'),('declaration','declarationDate')]:
                val=iso(item.get(name))
                if val is not None:
                    candidates.append({'security_id':event['security_id'],'ex_date':event['ex_date'],'symbol':symbol,'security_class':'COMMON','field':field,'value':val,'qualifier':'EXACT'})
            if item.get('currency')=='USD':
                amount=item.get('amount')
                if isinstance(amount,str):
                    candidates.append({'security_id':event['security_id'],'ex_date':event['ex_date'],'symbol':symbol,'security_class':'COMMON','field':'gross','value':amount.lstrip('$'),'qualifier':'EXACT'})
        facts,counts=filter_rows(candidates,allowed)
        receipt.update(state='RETRIEVED',error='NONE',discarded_source_rows=discarded+counts['rejected'],accepted_fact_rows=len(facts),facts=facts)
    except urllib.error.HTTPError as error:
        receipt['error']='HTTP_'+str(error.code);receipt['http_status']=error.code
    except (TimeoutError,socket.timeout):
        receipt['error']='TIMEOUT'
    except (urllib.error.URLError,ConnectionError):
        receipt['error']='NETWORK_ERROR'
    except (ValueError,AttributeError,TypeError,KeyError):
        receipt['error']='UNPARSEABLE_RESPONSE'
    return receipt


def main():
    p=argparse.ArgumentParser();p.add_argument('--probe',action='store_true');p.add_argument('--timeout',type=int,default=10)
    args=p.parse_args()
    if not args.probe or not 1<=args.timeout<=30:
        raise ValueError('Explicit --probe and bounded timeout required')
    rows=queue();symbols=sorted({r['symbol'] for r in rows}-PRIORITY)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures={s:pool.submit(one,s,[r for r in rows if r['symbol']==s],args.timeout) for s in symbols}
        receipts=[futures[s].result() for s in symbols]
    path=HERE/'nasdaq_attempts.json'
    if path.exists():
        raise FileExistsError('Refusing to overwrite previous attempts')
    path.write_text(json.dumps(receipts,ensure_ascii=False,indent=2,sort_keys=True)+'\n')
    states={}
    for r in receipts:states[r['error']]=states.get(r['error'],0)+1
    print(json.dumps({'ticker_attempts':len(receipts),'states':states,'accepted_facts':sum(r['accepted_fact_rows'] for r in receipts),'discarded_rows':sum(r['discarded_source_rows'] for r in receipts)},sort_keys=True))


if __name__=='__main__':
    main()
