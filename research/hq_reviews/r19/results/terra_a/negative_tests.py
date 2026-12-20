#!/usr/bin/env python3
"""Изолированные негативные пробы Terra A, без изменения входов и результатов."""
import contextlib
import csv
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('terra_a_coverage', HERE/'coverage.py')
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)
EXAMPLES = {}


class NegativeTests(unittest.TestCase):
    def setUp(self):
        self.base = dict(series='B',security_id='CUSIP.x',signal='2020-01-31',lag='2020-01-30',execution='2020-02-03',signed_order='-10')
        self.v = {**self.base, 'lag_status':'Q_conditional', 'lag_volume':'0'}

    def test_duplicates_isolate_every_spurious_row(self):
        for orders, volume in (([self.base,self.base],[self.v]), ([self.base],[self.v,self.v])):
            rows, errors = c.compare(orders, volume, False)
            self.assertEqual(rows, [])
            self.assertIn('duplicate',errors[0][1])
        safe = {**self.base, 'security_id':'CUSIP.safe'}
        safev = {**self.v, 'security_id':'CUSIP.safe'}
        rows, errors = c.compare([self.base,self.base,safe],[self.v,safev],True)
        self.assertEqual([r['security_id'] for r in rows],['CUSIP.safe'])
        self.assertIn('duplicate',errors[0][1])
        EXAMPLES['duplicate'] = 'STOP first_difference='+errors[0][1]

    def test_common_conflict_isolates_all_books(self):
        a, b = self.base, {**self.base,'series':'C'}
        rows, errors = c.compare([a,b],[self.v,{**self.v,'series':'C','lag_volume':'1'}],False)
        self.assertEqual(rows,[])
        self.assertIn('common volume conflict',errors[0][1])
        EXAMPLES['conflict'] = 'STOP first_difference='+errors[0][1]
        safe = {**self.base, 'security_id':'CUSIP.safe'}
        rows, errors = c.compare([a,b,safe],[self.v,{**self.v,'series':'C','lag_volume':'1'},{**self.v,'security_id':'CUSIP.safe'}],False)
        self.assertEqual([r['security_id'] for r in rows],['CUSIP.safe'])
        # Конфликт виден даже если одна из подач не сопоставилась
        rows, errors = c.compare([a],[self.v,{**self.v,'series':'C','lag_volume':'1'}],False)
        self.assertEqual(rows,[])
        self.assertIn('common volume conflict',errors[0][1])

    def test_q_and_dates(self):
        for val in ('','NaN','Infinity','-1','1.5'):
            rows, errors = c.compare([self.base],[{**self.v,'lag_volume':val}],False)
            self.assertFalse(rows, val); self.assertIn('invalid Q',errors[0][1])
        rows, errors = c.compare([self.base],[self.v],False)
        self.assertFalse(errors); self.assertEqual(rows[0]['lag_volume'],'0')
        for field, value in (('lag','2020-01-31'),('signal','2020-02-03'),('execution','2021-02-03'),('lag','bad')):
            a = {**self.base, field:value}; b = {**self.v,field:value}
            rows, errors = c.compare([a],[b],False)
            self.assertFalse(rows); self.assertIn('invalid dates',errors[0][1])

    def test_mismatch_and_absent_keys(self):
        for field, value in (('signed_order','11'),('execution','2020-02-04'),('lag','2020-01-29'),('signal','2020-01-30')):
            rows, errors = c.compare([self.base],[{**self.v,field:value}],False)
            self.assertEqual(rows, [])
            self.assertTrue(errors)

    def test_inventory_and_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            bodies = {c.SOURCES:b'chat,revision,path,sha256\nTerra A,bad,x,y\n', c.ORDER_PATH:b'x\n',c.VOLUME_PATH:b'x\n'}
            for path, data in bodies.items():
                f=root/path; f.parent.mkdir(parents=True,exist_ok=True); f.write_bytes(data)
            hashes = {p:hashlib.sha256(data).hexdigest() for p,data in bodies.items()}
            with self.assertRaisesRegex(c.Stop,'source inventory mismatch') as inventory:
                c.verified_inputs(root,hashes)
            EXAMPLES['inventory'] = 'STOP first_difference='+str(inventory.exception)
            (root/c.SOURCES).write_bytes(b'tampered')
            with self.assertRaisesRegex(c.Stop,'sha256 mismatch') as mismatch:
                c.verified_inputs(root,hashes)
            EXAMPLES['hash'] = 'STOP first_difference='+str(mismatch.exception)

    def test_stop_marks_stale_and_check_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out/'packages.csv').write_text('old result\n')
            for cause in ('sha256 mismatch: example','source inventory mismatch: Terra A'):
                with patch.object(c,'verified_inputs',side_effect=c.Stop(cause)), contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(c.run('write',out=out),1)
                self.assertEqual(output.getvalue(),f'STOP first_difference={cause}\n')
                state=json.loads((out/'stop.json').read_text())
                self.assertEqual((state['status'],state['prior_results'],state['first_difference']),('STOP','STALE',cause))
                self.assertEqual((out/'packages.csv').read_text(),'old result\n')
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(c.run('check',out=out),1)
                self.assertEqual(output.getvalue(),'STOP existing stop.json; run --write after resolving the cause\n')

    def test_key_stop_partial_and_preserved_aggregates(self):
        safe = {**self.base, 'security_id':'CUSIP.safe'}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out/'dates.csv').write_text('prior\n')
            with patch.object(c,'verified_inputs',return_value=([self.base,self.base,safe],[self.v,{**self.v,'security_id':'CUSIP.safe'}])), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(c.run('write',out=out),1)
            self.assertTrue(output.getvalue().startswith("STOP first_difference=duplicate orders:"))
            self.assertIn('orders counts=',(out/'stop.log').read_text())
            with (out/'partial_inputs.csv').open() as f:
                partial = list(csv.DictReader(f))
            self.assertEqual([r['security_id'] for r in partial],['CUSIP.safe'])
            self.assertEqual((out/'dates.csv').read_text(),'prior\n')
            self.assertEqual(json.loads((out/'stop.json').read_text())['partial_rows'],1)

    def test_crlf_corruption_is_detected_bytewise(self):
        rows, errors = c.compare([self.base],[self.v],False)
        self.assertFalse(errors)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            with patch.object(c,'verified_inputs',return_value=([self.base],[self.v])), patch.object(c,'compare',return_value=(rows,[])), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(c.run('write',out=out),0)
                path = out/'inputs.csv'
                before = path.read_bytes()
                altered = before.replace(b'\n',b'\r\n')
                self.assertNotEqual(altered,before)
                path.write_bytes(altered)
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(c.run('check',out=out),1)
                self.assertEqual(path.read_bytes(),altered)
                self.assertEqual(output.getvalue(),'STOP first_difference=output mismatch: inputs.csv\n')
                self.assertEqual(json.loads((out/'stop.json').read_text())['partial_status'],'ABSENT')
                EXAMPLES['crlf'] = output.getvalue().strip()

    def test_normal_outputs_are_written_as_utf8_lf_bytes(self):
        rows, errors = c.compare([self.base],[self.v],False)
        self.assertFalse(errors)
        original_write_text = Path.write_text
        normal_files = {'inputs.csv','packages.csv','dates.csv','coverage.log'}
        def guard_text(path, *args, **kwargs):
            if path.name in normal_files:
                raise AssertionError('normal output used text-mode write: '+path.name)
            return original_write_text(path, *args, **kwargs)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            with patch.object(c,'verified_inputs',return_value=([self.base],[self.v])), patch.object(c,'compare',return_value=(rows,[])), patch.object(Path,'write_text',guard_text), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(c.run('write',out=out),0)
                self.assertEqual(c.run('check',out=out),0)
            for name in sorted(normal_files):
                data = (out/name).read_bytes()
                self.assertIn(b'\n',data)
                self.assertNotIn(b'\r',data)
                self.assertEqual(data.decode('utf-8').encode('utf-8'),data)

    def test_two_stops_mark_previous_partial_stale(self):
        safe = {**self.base, 'security_id':'CUSIP.safe'}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out/'packages.csv').write_bytes(b'old bytes\n')
            with patch.object(c,'verified_inputs',return_value=([self.base,self.base,safe],[self.v,{**self.v,'security_id':'CUSIP.safe'}])), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(c.run('write',out=out),1)
            prior = (out/'partial_inputs.csv').read_bytes()
            self.assertEqual(json.loads((out/'stop.json').read_text())['partial_status'],'CURRENT')
            with (out/'partial_inputs.csv').open() as f:
                self.assertEqual([r['security_id'] for r in csv.DictReader(f)],['CUSIP.safe'])
            with patch.object(c,'verified_inputs',side_effect=c.Stop('sha256 mismatch: synthetic')), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(c.run('write',out=out),1)
            state = json.loads((out/'stop.json').read_text())
            self.assertEqual((state['status'],state['prior_results'],state['partial_status'],state['partial_rows']),('STOP','STALE','STALE',None))
            self.assertEqual((out/'partial_inputs.csv').read_bytes(),prior)
            self.assertEqual((out/'packages.csv').read_bytes(),b'old bytes\n')
            EXAMPLES['second_stop'] = output.getvalue().strip()
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(c.run('check',out=out),1)
            self.assertEqual(output.getvalue(),'STOP existing stop.json; run --write after resolving the cause\n')

    def test_optimized_python_stops(self):
        with tempfile.TemporaryDirectory() as d:
            code = "import importlib.util, pathlib, sys; s=importlib.util.spec_from_file_location('c',sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); sys.exit(m.run('write',out=pathlib.Path(sys.argv[2])))"
            p=subprocess.run([sys.executable,'-O','-c',code,str(HERE/'coverage.py'),d],text=True,capture_output=True,check=False)
            self.assertEqual(p.returncode,1)
            self.assertEqual(p.stdout,'STOP first_difference=optimized Python is prohibited\n')
            self.assertEqual(json.loads((Path(d)/'stop.json').read_text())['status'],'STOP')

    def test_statuses_and_union(self):
        for status in ('Q_late','outside_Q_zero','outside_Q_positive','no_nasdaq_row'):
            rows, errors = c.compare([self.base],[{**self.v,'lag_status':status,'lag_volume':''}],False)
            self.assertFalse(errors)
            p,d = c.summarize(rows,('2020-01-31',))
            self.assertEqual((p[0]['without_usable_Q_count'],d[0]['union_numerator']),(1,0))
        other = {**self.base,'series':'C'}
        rows, errors = c.compare([self.base,other],[self.v,{**self.v,'series':'C'}],False)
        self.assertFalse(errors)
        _, dates = c.summarize(rows,('2020-01-31','2020-02-28'))
        self.assertEqual((dates[0]['union_denominator'],dates[0]['B_denominator']),(1,1))
        self.assertEqual(dates[1]['union_coverage'],'UNKNOWN')
        other['security_id']='CUSIP.y'
        rows, errors = c.compare([self.base,other],[self.v,{**self.v,'series':'C','security_id':'CUSIP.y','lag_status':'Q_late','lag_volume':''}],False)
        self.assertFalse(errors)
        _, dates = c.summarize(rows,('2020-01-31',))
        self.assertEqual((dates[0]['union_denominator'],dates[0]['B_denominator']),(2,1))


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NegativeTests)
    tests = list(suite)
    result = unittest.TestResult()
    suite.run(result)
    for test in tests:
        failed = any(t == test for t, _ in result.errors + result.failures)
        print(f'{test._testMethodName}: {"FAIL" if failed else "PASS"}')
    for _, detail in result.errors + result.failures:
        print(detail)
    print('STOP examples:')
    for name in ('duplicate','conflict','hash','inventory','crlf','second_stop'):
        if name in EXAMPLES: print(EXAMPLES[name])
    print('STOP first_difference=optimized Python is prohibited')
    print('STOP existing stop.json; run --write after resolving the cause')
    sys.exit(0 if result.wasSuccessful() else 1)
