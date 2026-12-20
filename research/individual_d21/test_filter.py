#!/usr/bin/env python3
"""Synthetic-only leak check, no real source text is logged or printed."""
import contextlib
import copy
import io
import json
import logging
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from safe_filter import filter_rows, known_before_decision


def test():
    allowed={('CUSIP.000000001','2020-06-01'):{'symbol':'FAKE','security_class':'COMMON'}}
    base={'security_id':'CUSIP.000000001','ex_date':'2020-06-01','symbol':'FAKE',
          'security_class':'COMMON','field':'ex','value':'2020-06-01','qualifier':'EXACT'}
    marker='FORBIDDEN_SYNTHETIC_2025_NOT_TO_PRINT'
    rows=[dict(base,source_text=marker),dict(base,security_id='CUSIP.000000002',source_text=marker),
          dict(base,ex_date='2021-06-01',source_text=marker),dict(base,ex_date='2025-06-01',source_text=marker),
          dict(base,symbol='ELSE',source_text=marker),dict(base,security_class='PREFERRED',source_text=marker),
          dict(base,value='2025-06-01',source_text=marker),dict(base,value=marker,source_text=marker),
          dict(base,field='unrecognized',source_text=marker),dict(base,qualifier=marker,source_text=marker),
          dict(base,security_id=[marker]),dict(base,field=[marker]),dict(base,qualifier=[marker]),
          {'source_text':marker},None]
    capture=io.StringIO(); handler=logging.StreamHandler(capture); root=logging.getLogger();root.addHandler(handler)
    try:
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            filtered,counts=filter_rows(rows,allowed)
    finally:
        root.removeHandler(handler)
    if counts!={'accepted':1,'rejected':14} or len(filtered)!=1:
        raise AssertionError('Incorrect synthetic filter counts')
    if marker in capture.getvalue() or marker in json.dumps(filtered) or marker in json.dumps(counts):
        raise AssertionError('Rejected text leaked')
    if set(filtered[0])!={'security_id','ex_date','symbol','security_class','field','value','qualifier','event_match'}:
        raise AssertionError('Unexpected output fields')
    if known_before_decision('2020-01-02T10:00:00+00:00','2020-01-02T09:00:00+00:00')!='NO':
        raise AssertionError('Late information admitted')
    if known_before_decision('2020-01-02T10:00:00','2020-01-02T11:00:00+00:00')!='UNKNOWN':
        raise AssertionError('Timezone not enforced')
    if known_before_decision('2020-01-02T10:00:00Z','2020-01-02T11:00:00+00:00')!='YES':
        raise AssertionError('Earlier information rejected')
    if known_before_decision('2022-01-01T10:00:00Z','2022-01-01T11:00:00Z')!='UNKNOWN':
        raise AssertionError('Decision outside permitted period')
    alternate=dict(base,value='2020-06-02')
    result,_=filter_rows([alternate],allowed)
    if len(result)!=1 or result[0]['event_match']!='CONFLICT_UNBOUND':
        raise AssertionError('Unbound conflicting ex not labeled')
    plan=dict(base,field='issuer_paid',value='2020-06-15',qualifier='ON_OR_BEFORE')
    if filter_rows([plan],allowed)[0]:
        raise AssertionError('Plan promoted to actual payment')
    return {'status':'PASS','artificial_rows':len(rows),'accepted':counts['accepted'],
            'discarded':counts['rejected'],'discarded_text_logged':False,'timing_controls':4,
            'conflict_labeled':True,'plan_as_payment_rejected':True}


if __name__=='__main__':
    print(json.dumps(test(),sort_keys=True))
