#!/usr/bin/env python3
"""Synthetic-only tests for the pinned runner and zero-network failure paths."""
import contextlib
import copy
import csv
import hashlib
import io
import json
import logging
import pinned_runner as p


def digest(x):return hashlib.sha256(x).hexdigest()
def csvbytes(rows,fields):
    out=io.StringIO(newline='');w=csv.DictWriter(out,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
    return out.getvalue().encode()


def test():
    marker='FORBIDDEN_SYNTHETIC_2026_NOT_TO_PRINT'
    q=[];prior=[]
    for i in range(30):
        sid='CUSIP.'+str(i+1).zfill(9);symbol='FAKE'+str(i)
        q.append({'security_id':sid,'ex_date':'2020-06-01','symbol':symbol})
        prior.append({'security_id':sid,'ex_date':'2020-06-01','symbol':symbol,'class':'common','record_date':'2020-06-02','scheduled_pay_date':'2020-06-15','gross_per_historical_share':'0.45'})
    qraw=csvbytes(q,['security_id','ex_date','symbol']);praw=csvbytes(prior,list(prior[0]))
    oldraw=json.dumps([{'id':'proof1','sha256':'a'*64,'url':'https://sec.example/archive/2020/proof1','observed_utc':'2026-01-01T00:00:00Z'}]).encode()
    newraw=json.dumps([{'id':'proof2','source_sha256':'b'*64,'url':'https://sec.example/archive/2020/proof2','observed_utc':'2026-01-01T00:00:00Z'}]).encode()
    body=('''<p>'''+marker+'''</p><table><tr><th>Ex-Date</th><th>Record</th><th>Payable</th><th>Amount</th></tr>
    <tr><td>06/01/2020</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td></tr>
    <tr><td>06/01/2026</td><td>'''+marker+'''</td><td>06/15/2026</td><td>$9.99</td></tr></table>''').encode()
    src={'id':'synthetic_2020','security_id':q[0]['security_id'],'ex_date':'2020-06-01','symbol':q[0]['symbol'],'security_class':'COMMON',
         'url':'https://issuer.example/archive/2020/ordinary-dividend','expected_sha256':digest(body),'document_year':2020,'event_specific':True,
         'expected_headers':['ex date','record','payable','amount'],'event_anchor':{'record_date':'2020-06-02','payable_date':'2020-06-15','gross':'0.45'},
         'primary_listing_mic':'XNYS','identity_binding':'INDEPENDENTLY_VERIFIED_SINGLE_COMMON'}
    src['identity_evidence']=[
        {'id':'proof1','role':'CUSIP','security_id':src['security_id'],'symbol':src['symbol'],'security_class':'COMMON','primary_listing_mic':'XNYS','source_sha256':'a'*64,'locator':'synthetic locator 1','originating_entity':'CIK:0000000001','document_date':'2020-05-01'},
        {'id':'proof2','role':'PRIMARY_LISTING','security_id':src['security_id'],'symbol':src['symbol'],'security_class':'COMMON','primary_listing_mic':'XNYS','source_sha256':'b'*64,'locator':'synthetic locator 2','originating_entity':'CIK:0000000002','document_date':'2020-05-02'},
    ]
    def manifest(items):return json.dumps({'schema_version':1,'queue_sha256':digest(qraw),'sources':items},sort_keys=True).encode()
    names=('MANIFEST_SHA','QUEUE_SHA','D20_SHA','D20_SOURCES_SHA','NEW_SOURCES_SHA')
    original={x:getattr(p,x) for x in names};calls=[]
    def fake(url):
        calls.append(1);print(marker);logging.warning(marker);return 200,body,url
    capture=io.StringIO();handler=logging.StreamHandler(capture);root=logging.getLogger();root.addHandler(handler)
    try:
        p.QUEUE_SHA=digest(qraw);p.D20_SHA=digest(praw);p.D20_SOURCES_SHA=digest(oldraw);p.NEW_SOURCES_SHA=digest(newraw)
        def run(items,source='synthetic_2020',changed=None):
            raw=manifest(items);p.MANIFEST_SHA=digest(raw)
            if changed is not None:raw=changed(raw)
            return p.run_from_bytes(source,raw,qraw,praw,oldraw,newraw,fake)
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            empty=run([])
            tampered=run([src],changed=lambda x:x+b' ')
            wrong_class=copy.deepcopy(src);wrong_class['security_class']='PREFERRED';bad_class=run([wrong_class])
            no_anchor=copy.deepcopy(src);del no_anchor['event_anchor'];bad_anchor=run([no_anchor])
            wrong_anchor=copy.deepcopy(src);wrong_anchor['event_anchor']['gross']='0.50';bad_terms=run([wrong_anchor])
            wrong_key=copy.deepcopy(src);wrong_key['security_id']='CUSIP.999999999';bad_key=run([wrong_key])
            no_schema=copy.deepcopy(src);del no_schema['expected_headers'];bad_schema=run([no_schema])
            no_proof=copy.deepcopy(src);no_proof['identity_evidence']=no_proof['identity_evidence'][:1];bad_proof=run([no_proof])
            wrong_identity=copy.deepcopy(src);wrong_identity['identity_evidence'][0]['security_id']='CUSIP.999999999';bad_identity=run([wrong_identity])
            duplicate_proof=copy.deepcopy(src);duplicate_proof['identity_evidence'][1].update({'id':'proof1','source_sha256':'a'*64,'originating_entity':'CIK:0000000001'});same_proof=run([duplicate_proof])
            third_proof=copy.deepcopy(src);third_proof['identity_evidence'].append(copy.deepcopy(third_proof['identity_evidence'][1]));too_many=run([third_proof])
            same_origin=copy.deepcopy(src);same_origin['identity_evidence'][1]['originating_entity']='  cik:0000000001  ';same_filer=run([same_origin])
            future_url=copy.deepcopy(src);future_url['url']='https://issuer.example/archive/2026/future';bad_url=run([future_url])
            accepted=run([src])
    finally:
        root.removeHandler(handler)
        for name,value in original.items():setattr(p,name,value)
    states=[x['state'] for x in (empty,tampered,bad_class,bad_anchor,bad_terms,bad_key,bad_schema,bad_proof,bad_identity,same_proof,too_many,same_filer,bad_url,accepted)]
    expected=['SOURCE_NOT_APPROVED','MANIFEST_MISMATCH','CLASS_MISMATCH','ANCHOR_NOT_BOUND','ANCHOR_MISMATCH','BINDING_MISMATCH','SCHEMA_NOT_BOUND','IDENTITY_NOT_BOUND','IDENTITY_MISMATCH','IDENTITY_NOT_BOUND','IDENTITY_NOT_BOUND','IDENTITY_NOT_BOUND','URL_REJECTED','ONE_TARGET_ROW']
    if states!=expected or len(calls)!=1 or accepted.get('accepted_facts')!=4:raise AssertionError('Pinned runner controls failed')
    if marker in capture.getvalue() or marker in json.dumps([empty,tampered,bad_class,bad_anchor,bad_terms,bad_key,bad_schema,bad_proof,bad_identity,same_proof,too_many,same_filer,bad_url,accepted]):raise AssertionError('Rejected content leaked')
    return {'status':'PASS','rejected_before_network':13,'accepted_synthetic_request':1,'discarded_text_logged':False,'cli_overrides':False}


if __name__=='__main__':print(json.dumps(test(),sort_keys=True))
