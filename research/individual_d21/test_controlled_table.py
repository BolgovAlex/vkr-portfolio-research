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
    schema=['ex dividend','unused','record','payable','amount','extra']
    sample='''<html><p>CONTACT '''+marker+'''</p><table><tr><th>Ex-Dividend</th><th>unused</th><th>Record</th><th>Payable</th><th>Amount</th><th>extra</th></tr>
    <tr><td>06/01/2020</td><td>'''+marker+'''</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td><td>'''+marker+'''</td></tr>
    <tr><td>06/01/2026</td><td>'''+marker+'''</td><td>06/02/2026</td><td>06/15/2026</td><td>$5.00</td><td>'''+marker+'''</td></tr>
    <tr><td>06/03/2020</td><td>'''+marker+'''</td><td>06/01/2020</td><td>06/15/2020</td><td>$0.45</td><td>'''+marker+'''</td></tr></table></html>'''
    capture=io.StringIO();handler=logging.StreamHandler(capture);root=logging.getLogger();root.addHandler(handler)
    try:
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            facts,stats=extract_target(sample,binding,schema)
            bad_binding,bad_stats=extract_target(sample,{'security_id':[marker]},schema)
            ambiguous,ambiguous_stats=extract_target(sample.replace('</table>', '<tr><td>06/01/2020</td><td>x</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td></tr></table>'),binding,schema)
            class_doc='''<table><tr><th>Ex-Date</th><th>Symbol</th><th>Class</th><th>Record</th><th>Payable</th><th>Amount</th></tr>
            <tr><td>06/01/2020</td><td>ELSE</td><td>Preferred</td><td>06/02/2020</td><td>06/15/2020</td><td>$1.00</td></tr>
            <tr><td>06/01/2020</td><td>FAKE</td><td>Common</td><td>06/02/2020</td><td>06/15/2020</td><td>$0.45</td></tr></table>'''
            class_facts,class_stats=extract_target(class_doc,binding,['ex date','symbol','class','record','payable','amount'])
            duplicate_doc=class_doc.replace('<th>Class</th>','<th>Class</th><th>Class</th>').replace('<td>Preferred</td>','<td>Preferred</td><td>Common</td>').replace('<td>Common</td>','<td>Common</td><td>Common</td>')
            duplicate,duplicate_stats=extract_target(duplicate_doc,binding,['ex date','symbol','class','class','record','payable','amount'])
            preferred_doc=class_doc.replace('<th>Class</th>','<th>Share Type</th>').replace('<td>Common</td>','<td>Preferred</td>')
            preferred,preferred_stats=extract_target(preferred_doc,binding,['ex date','symbol','share type','record','payable','amount'])
            changed=sample.replace('06/01/2020</td><td>'+marker,'06/02/2020</td><td>'+marker,1).replace('06/02/2020</td><td>06/15/2020','06/03/2020</td><td>06/15/2020',1)
            conflict,conflict_stats=extract_target(changed,binding,schema,{'record_date':'2020-06-03','payable_date':'2020-06-15','gross':'0.45'})
            chronology,chronology_stats=extract_target(sample.replace('06/15/2020','05/30/2020',1),binding,schema)
            terms,terms_stats=extract_target(sample.replace('$0.45','$0.50',1),binding,schema,{'record_date':'2020-06-02','payable_date':'2020-06-15','gross':'0.45'})
    finally:root.removeHandler(handler)
    if stats!={'accepted_facts':4,'discarded_rows':2,'status':'ONE_TARGET_ROW'}:
        raise AssertionError('Mixed HTML result')
    if bad_binding or bad_stats['status']!='INVALID_BINDING' or ambiguous or ambiguous_stats['status']!='AMBIGUOUS_TARGET_ROWS':
        raise AssertionError('Ambiguous or invalid input accepted')
    if class_stats['status']!='ONE_TARGET_ROW' or class_stats['discarded_rows']!=1 or len(class_facts)!=4:
        raise AssertionError('Wrong issuer or class not rejected')
    if duplicate or duplicate_stats['status'] not in ('SCHEMA_NOT_BOUND','SCHEMA_CONFLICT') or preferred or preferred_stats['status']!='NO_TARGET_ROW':
        raise AssertionError('Ambiguous class header or preferred class accepted')
    if conflict_stats['status']!='CONFLICT_EVENT_BOUND' or next(x for x in conflict if x['field']=='ex')['event_match']!='CONFLICT_UNBOUND':
        raise AssertionError('Bound ex disagreement not preserved')
    if chronology_stats['status']!='CHRONOLOGY_CONFLICT':
        raise AssertionError('Contradictory chronology not marked')
    if terms_stats['status']!='TERMS_CONFLICT':
        raise AssertionError('Contradictory terms not marked')
    if marker in capture.getvalue() or marker in json.dumps(facts) or marker in json.dumps(stats):
        raise AssertionError('Non-target content leaked')
    if {r['field'] for r in facts}!={'ex','record','payable','gross'}:
        raise AssertionError('Missing expected target fields')
    return {'status':'PASS','target_rows':1,'accepted_facts':4,'discarded_rows':stats['discarded_rows'],
            'discarded_text_logged':False,'ambiguous_rows_rejected':True,'invalid_binding_rejected':True,'wrong_class_rejected':True,
            'duplicate_header_rejected':True,'conflict_recorded':True,'chronology_conflict_recorded':True,'terms_conflict_recorded':True}


if __name__=='__main__':print(json.dumps(test(),sort_keys=True))
