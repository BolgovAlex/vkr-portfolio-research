#!/usr/bin/env python3
"""Fail-closed request, redirect and parser path for a pre-bound D21 event."""
import contextlib
import hashlib
import io
import logging
import re
import socket
import sys
import urllib.error
import urllib.request

from controlled_table import extract_target, valid_schema
from safe_filter import filter_urls, known_before_decision

MAX_BYTES=2_000_000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,msg,headers,newurl):
        return None


def _get(url):
    opener=urllib.request.build_opener(_NoRedirect())
    request=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0 D21 bounded historical source','Accept':'text/html'})
    with opener.open(request,timeout=15) as response:
        return response.status,response.read(MAX_BYTES+1),response.geturl()


def run_bound_request(candidate, authorized, published_at=None, decision_at=None, transport=None):
    """Return only target facts, hashes, counts and fixed status codes; no raw output."""
    accepted,_=filter_urls([candidate],authorized)
    empty={'state':'URL_REJECTED','source_sha256':'UNKNOWN','source_bytes':0,
           'accepted_facts':0,'discarded_rows':0,'asof_decision':'UNKNOWN','facts':[]}
    if len(accepted)!=1:return empty
    url=accepted[0]['url'];binding={k:accepted[0][k] for k in ('security_id','ex_date','symbol','security_class')}
    meta=authorized[(binding['security_id'],binding['ex_date'])]['urls'][url]
    if meta.get('identity_binding')!='INDEPENDENTLY_VERIFIED_SINGLE_COMMON':
        return {**empty,'state':'IDENTITY_NOT_BOUND'}
    expected_hash=meta.get('expected_sha256')
    if not isinstance(expected_hash,str) or not re.fullmatch(r'[0-9a-f]{64}',expected_hash):
        return {**empty,'state':'VERSION_NOT_BOUND'}
    if not valid_schema(meta.get('expected_headers')):
        return {**empty,'state':'SCHEMA_NOT_BOUND'}
    capture=io.StringIO();old_disable=logging.root.manager.disable
    try:
        logging.disable(sys.maxsize)
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            try:
                status,body,final_url=(transport or _get)(url)
            except urllib.error.HTTPError as error:
                state='REDIRECT_BLOCKED' if 300<=error.code<400 else 'HTTP_ERROR'
                return {**empty,'state':state}
            except (TimeoutError,socket.timeout):return {**empty,'state':'TIMEOUT'}
            except Exception:return {**empty,'state':'NETWORK_ERROR'}
            if not isinstance(status,int) or not isinstance(body,bytes) or not isinstance(final_url,str):
                return {**empty,'state':'INVALID_RESPONSE'}
            if 300<=status<400 or final_url!=url:return {**empty,'state':'REDIRECT_BLOCKED'}
            if status!=200:return {**empty,'state':'HTTP_ERROR'}
            if len(body)>MAX_BYTES:return {**empty,'state':'BODY_TOO_LARGE'}
            actual_hash=hashlib.sha256(body).hexdigest()
            if actual_hash!=expected_hash:return {**empty,'state':'VERSION_MISMATCH'}
            try:document=body.decode('utf-8')
            except UnicodeDecodeError:return {**empty,'state':'INVALID_ENCODING'}
            try:facts,stats=extract_target(document,binding,meta.get('expected_headers'),meta.get('event_anchor'))
            except Exception:return {**empty,'state':'PARSER_ERROR'}
        state=stats['status']
        causal_time='UNKNOWN'
        if (meta.get('publication_verified') is True and meta.get('decision_verified') is True
                and meta.get('published_at')==published_at and meta.get('decision_at')==decision_at):
            causal_time=known_before_decision(published_at,decision_at)
        return {'state':state,'source_sha256':actual_hash,'source_bytes':len(body),
                'accepted_facts':stats['accepted_facts'],'discarded_rows':stats['discarded_rows'],
                'asof_decision':causal_time,'identity_basis':'PREBOUND_SEPARATE_EVIDENCE_NOT_THIS_TABLE','facts':facts}
    finally:
        logging.disable(old_disable)
