#!/usr/bin/env python3
"""Frozen D21 allowlist runner: no caller-supplied paths, URLs or overrides."""
import argparse
import csv
from decimal import Decimal,InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import unicodedata

from bounded_request import run_bound_request
from controlled_table import valid_schema
from safe_filter import filter_urls, _date

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
MANIFEST_SHA='4d850e6ac992f96b64a00a69093fb868ceb0f1cdf0e329890b667a9572583dfa'
QUEUE_SHA='39bbeb0c0f16494ffaacc4c2f2c86285cd2c80d915a7afe886846926d7e39eb5'
D20_SHA='effea13d5fad42ad94e630237e128306a85070d29a2cda28980dd0e7bd09e4c4'
D20_SOURCES_SHA='db5481bab09013a807f8146887590316fd1caab049a896aaca8f38ab2157ac17'
NEW_SOURCES_SHA='bde18323281667c9885f55f5aa0f31fde12428fe696213ba67edb245994013e5'


def _hash(raw):return hashlib.sha256(raw).hexdigest()


def validate_binding(item,queue,prior,source_map):
    if type(item) is not dict:return 'BINDING_INVALID'
    fields=('id','security_id','ex_date','symbol','security_class','url','expected_sha256')
    if not all(isinstance(item.get(x),str) for x in fields):return 'BINDING_INVALID'
    if not re.fullmatch(r'[a-z0-9_]{3,80}',item['id']):return 'BINDING_INVALID'
    key=(item['security_id'],item['ex_date']);q=queue.get(key);old=prior.get(key)
    if not q or not old or q['symbol']!=item['symbol'] or old['symbol']!=item['symbol']:
        return 'BINDING_MISMATCH'
    if item['security_class']!='COMMON' or old['class'].strip().lower()!='common':return 'CLASS_MISMATCH'
    if item.get('document_year') not in (2019,2020,2021) or item.get('event_specific') is not True:return 'VERSION_NOT_BOUND'
    if not re.fullmatch(r'[0-9a-f]{64}',item['expected_sha256']):return 'VERSION_NOT_BOUND'
    if not valid_schema(item.get('expected_headers')):return 'SCHEMA_NOT_BOUND'
    anchor=item.get('event_anchor')
    if type(anchor) is not dict or set(anchor)!={'record_date','payable_date','gross'}:return 'ANCHOR_NOT_BOUND'
    try:
        same=(anchor['record_date']==old['record_date'] and anchor['payable_date']==old['scheduled_pay_date']
              and Decimal(str(anchor['gross']))==Decimal(old['gross_per_historical_share']))
    except (InvalidOperation,KeyError,TypeError):return 'ANCHOR_NOT_BOUND'
    if not same:return 'ANCHOR_MISMATCH'
    proofs=item.get('identity_evidence')
    if type(proofs) is not list or len(proofs)!=2 or any(type(x) is not dict for x in proofs):return 'IDENTITY_NOT_BOUND'
    if {x.get('role') for x in proofs}!={'CUSIP','PRIMARY_LISTING'}:return 'IDENTITY_NOT_BOUND'
    if item.get('primary_listing_mic') not in ('XNYS','XNAS'):return 'IDENTITY_NOT_BOUND'
    ids=[];hashes=[];urls=[];origins=[]
    for proof in proofs:
        ref=proof.get('id');source=source_map.get(ref) if isinstance(ref,str) else None
        if source is None:return 'IDENTITY_NOT_BOUND'
        sha=source.get('sha256',source.get('source_sha256',''));url=source.get('url')
        if not isinstance(sha,str) or not re.fullmatch(r'[0-9a-f]{64}',sha) or not isinstance(url,str):return 'IDENTITY_NOT_BOUND'
        if any(proof.get(k)!=item[k] for k in ('security_id','symbol','security_class','primary_listing_mic')):return 'IDENTITY_MISMATCH'
        document_date=proof.get('document_date')
        if (proof.get('source_sha256')!=sha or not isinstance(proof.get('locator'),str) or not proof['locator']
                or not isinstance(proof.get('originating_entity'),str) or not proof['originating_entity']
                or not isinstance(document_date,str) or _date(document_date)!=document_date
                or not isinstance(source.get('observed_utc'),str)):return 'IDENTITY_NOT_BOUND'
        origin=unicodedata.normalize('NFKC',proof['originating_entity']).strip().upper()
        if not re.fullmatch(r'(?:CIK:[0-9]{10}|LEI:[A-Z0-9]{20})',origin):return 'IDENTITY_NOT_BOUND'
        ids.append(ref);hashes.append(sha);urls.append(url);origins.append(origin)
    if min(len(set(ids)),len(set(hashes)),len(set(urls)),len(set(origins)))<2:return 'IDENTITY_NOT_BOUND'
    if item.get('identity_binding')!='INDEPENDENTLY_VERIFIED_SINGLE_COMMON':return 'IDENTITY_NOT_BOUND'
    candidate={k:item[k] for k in ('security_id','ex_date','symbol','security_class','url')}
    meta={k:v for k,v in item.items() if k not in ('id','security_id','ex_date','symbol','security_class','url')}
    authorized={(item['security_id'],item['ex_date']):{'symbol':item['symbol'],'security_class':'COMMON','urls':{item['url']:meta}}}
    approved,_=filter_urls([candidate],authorized)
    if len(approved)!=1:return 'URL_REJECTED'
    return 'OK'


def run_from_bytes(source_id,manifest_raw,queue_raw,prior_raw,old_sources_raw,new_sources_raw,transport=None):
    if _hash(manifest_raw)!=MANIFEST_SHA:return {'state':'MANIFEST_MISMATCH'}
    if _hash(queue_raw)!=QUEUE_SHA:return {'state':'QUEUE_MISMATCH'}
    if _hash(prior_raw)!=D20_SHA or _hash(old_sources_raw)!=D20_SOURCES_SHA or _hash(new_sources_raw)!=NEW_SOURCES_SHA:return {'state':'PRIOR_INPUT_MISMATCH'}
    try:
        manifest=json.loads(manifest_raw)
        qrows=list(csv.DictReader(io.StringIO(queue_raw.decode('utf-8-sig'))))
        drows=list(csv.DictReader(io.StringIO(prior_raw.decode('utf-8-sig'))))
        old_sources=json.loads(old_sources_raw);new_sources=json.loads(new_sources_raw)
        queue={(x['security_id'],x['ex_date']):x for x in qrows}
        relevant=[x for x in drows if (x['security_id'],x['ex_date']) in queue]
        prior={(x['security_id'],x['ex_date']):x for x in relevant}
        source_map={x['id']:x for x in old_sources+new_sources}
        items=manifest['sources']
        if manifest.get('schema_version')!=1 or manifest.get('queue_sha256')!=QUEUE_SHA or type(items) is not list:return {'state':'MANIFEST_INVALID'}
        if len(qrows)!=30 or len(queue)!=30 or len(relevant)!=30 or len(prior)!=30 or len(source_map)!=len(old_sources)+len(new_sources) or len({x.get('id') for x in items if type(x) is dict})!=len(items):return {'state':'MANIFEST_INVALID'}
        for item in items:
            state=validate_binding(item,queue,prior,source_map)
            if state!='OK':return {'state':state}
        chosen=next((x for x in items if x['id']==source_id),None)
        if chosen is None:return {'state':'SOURCE_NOT_APPROVED'}
        candidate={k:chosen[k] for k in ('security_id','ex_date','symbol','security_class','url')}
        meta={k:v for k,v in chosen.items() if k not in ('id','security_id','ex_date','symbol','security_class','url')}
        authorized={(chosen['security_id'],chosen['ex_date']):{'symbol':chosen['symbol'],'security_class':'COMMON','urls':{chosen['url']:meta}}}
        return run_bound_request(candidate,authorized,chosen.get('published_at'),chosen.get('decision_at'),transport)
    except (ValueError,TypeError,KeyError,UnicodeDecodeError,json.JSONDecodeError):return {'state':'MANIFEST_INVALID'}


class _QuietParser(argparse.ArgumentParser):
    def error(self,message):
        self.exit(2,'ERROR INVALID_ARGUMENTS\n')


def main():
    parser=_QuietParser();parser.add_argument('--verify',action='store_true');parser.add_argument('--source-id')
    args=parser.parse_args()
    if args.verify and args.source_id:raise ValueError('Choose verify or source id')
    if not args.verify and args.source_id is None:raise ValueError('Choose verify or source id')
    raw=[(HERE/'source_bindings.json').read_bytes(),(HERE/'queue.csv').read_bytes(),
         (ROOT/'research/individual_d20/dividend_register.csv').read_bytes(),
         (ROOT/'research/individual_d20/source_registry.json').read_bytes(),(HERE/'new_sources.json').read_bytes()]
    result=run_from_bytes('' if args.verify else args.source_id,*raw)
    if args.verify and result.get('state')=='SOURCE_NOT_APPROVED':result={'state':'PASS','approved_sources':len(json.loads(raw[0])['sources']),'network_requests':0}
    print(json.dumps(result,sort_keys=True))
    if args.verify and result.get('state')!='PASS':sys.exit(1)
    if not args.verify and result.get('state')!='ONE_TARGET_ROW':sys.exit(1)


if __name__=='__main__':main()
