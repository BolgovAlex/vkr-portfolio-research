#!/usr/bin/env python3
"""Synthetic integration test for mixed HTML, columns and stdout/stderr isolation."""
import contextlib
import io
import json
import logging
from controlled_table import extract_target


def test():
    marker='FORBIDDEN_SYNTHETIC_2026_NOT_TO_PRINT'
    binding={'security_id':'CUSIP.000000001','ex_date':'2020-06-01','symbol':'FAKE','security_class':'COMMON'}
    sample='''<html><p>CONTACT '''+marker+'''</p><table><tr><th>Ex-Dividend</th><th>unused</th><th>Record</th><th>Payable</th><th>Amount</th><th>extra</th></tr>
    <tr><td>06/01/2020</td><td>'''+marker+'''</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td><td>'''+marker+'''</td></tr>
    <tr><td>06/01/2026</td><td>'''+marker+'''</td><td>06/02/2026</td><td>06/15/2026</td><td>$5.00</td><td>'''+marker+'''</td></tr>
    <tr><td>06/03/2020</td><td>'''+marker+'''</td><td>06/01/2020</td><td>06/15/2020</td><td>$0.45</td><td>'''+marker+'''</td></tr></table></html>'''
    capture=io.StringIO();handler=logging.StreamHandler(capture);root=logging.getLogger();root.addHandler(handler)
    try:
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            facts,stats=extract_target(sample,binding)
            bad_binding,bad_stats=extract_target(sample,{'security_id':[marker]})
            ambiguous,ambiguous_stats=extract_target(sample.replace('</table>', '<tr><td>06/01/2020</td><td>x</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td></tr></table>'),binding)
            class_doc='''<table><tr><th>Ex-Date</th><th>Symbol</th><th>Class</th><th>Record</th><th>Payable</th><th>Amount</th></tr>
            <tr><td>06/01/2020</td><td>ELSE</td><td>Preferred</td><td>06/02/2020</td><td>06/15/2020</td><td>$1.00</td></tr>
            <tr><td>06/01/2020</td><td>FAKE</td><td>Common</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td></tr></table>'''
            class_facts,class_stats=extract_target(class_doc,binding)
    finally:root.removeHandler(handler)
    if stats!={'accepted_facts':4,'discarded_rows':2,'status':'ONE_TARGET_ROW'}:
        raise AssertionError('Mixed HTML result')
    if bad_binding or bad_stats['status']!='INVALID_BINDING' or ambiguous or ambiguous_stats['status']!='AMBIGUOUS_TARGET_ROWS':
        raise AssertionError('Ambiguous or invalid input accepted')
    if class_stats['status']!='ONE_TARGET_ROW' or class_stats['discarded_rows']!=1 or len(class_facts)!=4:
        raise AssertionError('Wrong issuer or class not rejected')
    if marker in capture.getvalue() or marker in json.dumps(facts) or marker in json.dumps(stats):
        raise AssertionError('Non-target content leaked')
    if {r['field'] for r in facts}!={'ex','record','payable','gross'}:
        raise AssertionError('Missing expected target fields')
    return {'status':'PASS','target_rows':1,'accepted_facts':4,'discarded_rows':stats['discarded_rows'],
            'discarded_text_logged':False,'ambiguous_rows_rejected':True,'invalid_binding_rejected':True,'wrong_class_rejected':True}


if __name__=='__main__':print(json.dumps(test(),sort_keys=True))
