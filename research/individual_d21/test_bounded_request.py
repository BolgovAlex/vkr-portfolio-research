#!/usr/bin/env python3
"""Synthetic end-to-end controls: request, redirect, parser, timing and logging."""
import contextlib
import copy
import hashlib
import io
import json
import logging
from bounded_request import run_bound_request


def test():
    marker='FORBIDDEN_SYNTHETIC_2026_NOT_TO_PRINT'
    good='https://issuer.example/archive/2020/ordinary-dividend'
    future='https://issuer.example/archive/%EF%BC%92%EF%BC%90%EF%BC%92%EF%BC%96/future-value'
    row={'security_id':'CUSIP.000000001','ex_date':'2020-06-01','symbol':'FAKE','security_class':'COMMON','url':good}
    auth={('CUSIP.000000001','2020-06-01'):{'symbol':'FAKE','security_class':'COMMON','urls':{
        good:{'document_year':2020,'event_specific':True,'identity_binding':'INDEPENDENTLY_VERIFIED_SINGLE_COMMON',
              'publication_verified':True,'decision_verified':True,'published_at':'2020-06-02T10:00:00Z','decision_at':'2020-06-01T10:00:00Z'},
        future:{'document_year':2020,'event_specific':True,'identity_binding':'INDEPENDENTLY_VERIFIED_SINGLE_COMMON'}}}}
    mixed=('''<p>'''+marker+'''</p><table><tr><th>Ex-Dividend</th><th>unused</th><th>Record</th><th>Payable</th><th>Amount</th><th>extra</th></tr>
    <tr><td>06/01/2020</td><td>'''+marker+'''</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td><td>'''+marker+'''</td></tr>
    <tr><td>06/01/2026</td><td>'''+marker+'''</td><td>06/02/2026</td><td>06/15/2026</td><td>$9.99</td></tr></table>''').encode()
    meta=auth[('CUSIP.000000001','2020-06-01')]['urls'][good]
    meta['expected_sha256']=hashlib.sha256(mixed).hexdigest()
    meta['expected_headers']=['ex dividend','unused','record','payable','amount','extra']
    meta['event_anchor']={'record_date':'2020-06-02','payable_date':'2020-06-15','gross':'0.45'}
    calls=[]
    def fake(url):
        calls.append(1)
        print(marker)
        logging.warning(marker)
        return 200,mixed,url
    def redirect(url):return 302,b'',future
    def noisy_error(url):
        print(marker)
        logging.error(marker)
        raise ValueError(marker)
    def invalid(url):return 200,b'\xff',url
    def wrong_version(url):return 200,('Edition 2026 '+marker).encode()+mixed,url
    capture=io.StringIO();handler=logging.StreamHandler(capture);root=logging.getLogger();root.addHandler(handler)
    try:
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            good_result=run_bound_request(row,auth,'2020-06-02T10:00:00Z','2020-06-01T10:00:00Z',fake)
            unbound_time=run_bound_request(row,auth,'2020-05-01T10:00:00Z','2020-06-01T10:00:00Z',fake)
            rejected=run_bound_request(dict(row,url=future),auth,transport=fake)
            wrong_class=run_bound_request(dict(row,security_class='PREFERRED'),auth,transport=fake)
            no_identity=copy.deepcopy(auth);del no_identity[('CUSIP.000000001','2020-06-01')]['urls'][good]['identity_binding']
            unbound=run_bound_request(row,no_identity,transport=fake)
            no_schema=copy.deepcopy(auth);del no_schema[('CUSIP.000000001','2020-06-01')]['urls'][good]['expected_headers']
            unbound_schema=run_bound_request(row,no_schema,transport=fake)
            redirect_result=run_bound_request(row,auth,transport=redirect)
            error_result=run_bound_request(row,auth,transport=noisy_error)
            encoding_auth=copy.deepcopy(auth);encoding_auth[('CUSIP.000000001','2020-06-01')]['urls'][good]['expected_sha256']=hashlib.sha256(b'\xff').hexdigest()
            encoding_result=run_bound_request(row,encoding_auth,transport=invalid)
            version_result=run_bound_request(row,auth,transport=wrong_version)
            no_version=copy.deepcopy(auth);del no_version[('CUSIP.000000001','2020-06-01')]['urls'][good]['expected_sha256']
            unbound_version=run_bound_request(row,no_version,transport=fake)
    finally:root.removeHandler(handler)
    if good_result['state']!='ONE_TARGET_ROW' or good_result['accepted_facts']!=4 or good_result['asof_decision']!='NO':
        raise AssertionError('Target event or timing failed')
    if unbound_time['asof_decision']!='UNKNOWN':
        raise AssertionError('Unbound publication time accepted')
    if rejected['state']!='URL_REJECTED' or wrong_class['state']!='URL_REJECTED' or unbound['state']!='IDENTITY_NOT_BOUND' or unbound_schema['state']!='SCHEMA_NOT_BOUND' or len(calls)!=2:
        raise AssertionError('Unbound source or class reached transport')
    if redirect_result['state']!='REDIRECT_BLOCKED' or error_result['state']!='NETWORK_ERROR' or encoding_result['state']!='INVALID_ENCODING':
        raise AssertionError('Redirect or error not blocked')
    if version_result['state']!='VERSION_MISMATCH' or unbound_version['state']!='VERSION_NOT_BOUND':
        raise AssertionError('Unbound source version accepted')
    if marker in capture.getvalue() or marker in json.dumps([good_result,unbound_time,rejected,wrong_class,unbound,unbound_schema,redirect_result,error_result,encoding_result,version_result,unbound_version]):
        raise AssertionError('Non-target content leaked')
    return {'status':'PASS','target_facts':good_result['accepted_facts'],'discarded_rows':good_result['discarded_rows'],
            'unbound_requests_blocked':4,'redirect_blocked':True,'error_sanitized':True,
            'invalid_encoding_blocked':True,'late_publication_blocked':True,'discarded_text_logged':False,
            'wrong_version_blocked':True,'unbound_version_blocked':True}


if __name__=='__main__':print(json.dumps(test(),sort_keys=True))
