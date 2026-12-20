#!/usr/bin/env python3
"""Synthetic-only navigation test: never print rejected source rows or links."""
import contextlib
import io
import json
import logging
from safe_filter import filter_urls


def test():
    marker='FORBIDDEN_SYNTHETIC_2026_NOT_TO_PRINT'
    good='https://issuer.example/archive/2020/ordinary-dividend'
    future='https://issuer.example/archive/2026/future-dividend-value'
    encoded='https://issuer.example/archive/202%36/future-dividend-value'
    fullwidth='https://issuer.example/archive/２０２６/future-dividend-value'
    percent_fullwidth='https://issuer.example/archive/%EF%BC%92%EF%BC%90%EF%BC%92%EF%BC%96/future-dividend-value'
    nested_entity='https://issuer.example/archive/&amp;#50;026/future-dividend-value'
    split_year='https://issuer.example/archive/20\t26/future-dividend-value'
    generic='https://issuer.example/current-dividend-value'
    old='https://issuer.example/archive/2020/other-event'
    base={'security_id':'CUSIP.000000001','ex_date':'2020-06-01','symbol':'FAKE','security_class':'COMMON','url':good}
    auth={('CUSIP.000000001','2020-06-01'):{'symbol':'FAKE','security_class':'COMMON','urls':{
        good:{'document_year':2020,'event_specific':True},
        future:{'document_year':2020,'event_specific':True},
        encoded:{'document_year':2020,'event_specific':True},
        fullwidth:{'document_year':2020,'event_specific':True},
        percent_fullwidth:{'document_year':2020,'event_specific':True},
        nested_entity:{'document_year':2020,'event_specific':True},
        split_year:{'document_year':2020,'event_specific':True},
        generic:{'document_year':2020,'event_specific':False},
        old:{'document_year':2022,'event_specific':True}}}}
    rows=[dict(base,source_text=marker),dict(base,url=future),dict(base,url=encoded),dict(base,url=fullwidth),
          dict(base,url=percent_fullwidth),dict(base,url=nested_entity),dict(base,url=split_year),
          dict(base,url=generic),dict(base,url=old),dict(base,url=good+'?other=1'),
          dict(base,symbol='ELSE'),dict(base,security_id='CUSIP.000000002'),
          dict(base,ex_date='2020-07-01'),dict(base,security_class='PREFERRED'),
          dict(base,url=[marker]),dict(base,url='http://issuer.example/archive/2020/ordinary-dividend'),
          {'source_text':marker},None]
    capture=io.StringIO();handler=logging.StreamHandler(capture);root=logging.getLogger();root.addHandler(handler)
    try:
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            accepted,counts=filter_urls(rows,auth)
    finally:
        root.removeHandler(handler)
    if counts!={'accepted':1,'rejected':17} or len(accepted)!=1:
        raise AssertionError('Incorrect synthetic URL filter counts')
    if marker in capture.getvalue() or marker in json.dumps(accepted) or marker in json.dumps(counts):
        raise AssertionError('Rejected text leaked')
    if set(accepted[0])!={'security_id','ex_date','symbol','security_class','url'}:
        raise AssertionError('Unexpected URL output fields')
    return {'status':'PASS','artificial_rows':len(rows),'accepted':counts['accepted'],
            'discarded':counts['rejected'],'discarded_text_logged':False}


if __name__=='__main__':
    print(json.dumps(test(),sort_keys=True))
