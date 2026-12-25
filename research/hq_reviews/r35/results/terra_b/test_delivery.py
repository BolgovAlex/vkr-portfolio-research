"""Проверка формата передачи искусственного платежа и выходных таблиц"""

import csv
from fractions import Fraction
import os
from pathlib import Path
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run


class DeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run.calculate(ROOT)

    def test_three_payments_are_exact_seven_string_fields(self):
        rows = self.result['notices']
        self.assertEqual([r['model'] for r in rows], ['H', 'B', 'M'])
        self.assertEqual([r['amount_usd'] for r in rows], ['12.5', '0', '7.25'])
        self.assertEqual([Fraction(r['amount_usd']) for r in rows],
                         [Fraction(25, 2), Fraction(0), Fraction(29, 4)])
        for row in rows:
            payment = {name: row[name] for name in run.PAYMENT_ORDER}
            self.assertEqual(set(payment), run.PAYMENT_FIELDS)
            self.assertTrue(all(type(value) is str for value in payment.values()))
            self.assertEqual((row['date'], row['planned']), ('2020-03-01', '2020-03-01'))
            self.assertEqual((row['status'], row['scope'], row['authorization']),
                             ('PASS', 'SYNTHETIC', 'NOT_GRANTED'))
            self.assertEqual((row['actual_credit'], row['cash_available']), ('UNKNOWN', 'UNKNOWN'))

    def test_nine_refusals_never_return_payment(self):
        rows = {r['case']: r for r in self.result['refusals']}
        self.assertEqual(set(rows), {'missing_notice', 'changed_amount_rehashed', 'other_right',
                                     'duplicate_json_field', 'missing_amount', 'wrong_paid_date',
                                     'wrong_scope', 'unknown_right_key', 'other_reference'})
        self.assertEqual(rows['missing_notice']['status'], 'UNKNOWN')
        self.assertTrue(all(row['status'] == 'STOP' for key, row in rows.items() if key != 'missing_notice'))
        self.assertTrue(all(row['payment_present'] == 'NO' for row in rows.values()))
        altered = rows['changed_amount_rehashed']
        self.assertEqual(altered['supplied_sha256'], altered['bytes_sha256'])
        self.assertNotEqual(altered['supplied_sha256'], altered['independent_notice_sha256'])

    def test_malformed_provider_responses_are_rejected(self):
        base = dict(status='PASS', reason='test', scope='SYNTHETIC', authorization='NOT_GRANTED')
        payment = dict(model='H', security_id='TEST.RIGHT.H', origin='2020-02-20', planned='2020-03-01',
                       date='2020-03-01', amount_usd='12.5', reference='TEST.REF.H')
        bad = [dict(base), dict(base, payment=dict(payment, amount_usd=12.5)),
               dict(base, payment=dict(payment, other='unexpected')),
               dict(base, payment=payment, authorization='GRANTED')]
        for response in bad:
            with self.subTest(response=response), self.assertRaises(ValueError):
                run.checked_response(response, 'PASS')
        with self.assertRaises(ValueError):
            run.checked_response(dict(base, status='STOP', payment=payment), 'STOP')

    def test_pinned_input_versions_are_exact(self):
        versions = {r['path']: r['sha256'] for r in self.result['input_versions']}
        self.assertEqual(versions, run.PINS)
        for path, digest in versions.items():
            self.assertEqual(run.sha((ROOT / path).read_bytes()), digest)

    def test_build_uses_source_bytes_even_with_stale_bytecode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            role = root / 'research/hq_reviews/r35/results/terra_b'
            role.mkdir(parents=True)
            for name in ('run.py', 'notice.py'):
                shutil.copyfile(HERE / name, role / name)
            for path in run.PINS:
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, target)
            fixture = root / run.FIXTURES
            original = fixture.read_bytes()
            altered = original.replace(bytes((92, 110)), bytes((92, 116)), 1)
            self.assertNotEqual(altered, original)
            self.assertEqual(len(altered), len(original))
            timestamp = 1600000000
            fixture.write_bytes(altered)
            os.utime(fixture, (timestamp, timestamp))
            py_compile.compile(str(fixture), doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
            fixture.write_bytes(original)
            os.utime(fixture, (timestamp, timestamp))
            probe = ('import importlib.util,sys; '
                     's=importlib.util.spec_from_file_location("probe",sys.argv[1]); '
                     'm=importlib.util.module_from_spec(s); s.loader.exec_module(m); print(m.encode({})[-1])')
            stale = subprocess.run([sys.executable, '-I', '-B', '-c', probe, str(fixture)],
                                   check=True, capture_output=True, text=True)
            self.assertEqual(stale.stdout.strip(), '9')
            provider = role / 'notice.py'
            original_provider = provider.read_bytes()
            altered_provider = original_provider.replace(b'pinned_synthetic_notice', b'poison_synthetic_notice', 1)
            self.assertNotEqual(altered_provider, original_provider)
            self.assertEqual(len(altered_provider), len(original_provider))
            provider.write_bytes(altered_provider)
            os.utime(provider, (timestamp, timestamp))
            py_compile.compile(str(provider), doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
            provider.write_bytes(original_provider)
            os.utime(provider, (timestamp, timestamp))
            probe_provider = ('import importlib.util,sys; '
                              's=importlib.util.spec_from_file_location("probe",sys.argv[1]); '
                              'm=importlib.util.module_from_spec(s); s.loader.exec_module(m); '
                              'print("poison_synthetic_notice" in m.provide.__code__.co_consts)')
            stale_provider = subprocess.run([sys.executable, '-I', '-B', '-c', probe_provider, str(provider)],
                                            check=True, capture_output=True, text=True)
            self.assertEqual(stale_provider.stdout.strip(), 'True')
            completed = subprocess.run([sys.executable, '-I', '-B', str(role / 'run.py'), str(root),
                                        str(root / 'out')], cwd=root, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn('3 искусственных извещения', completed.stdout)
            with (root / 'out/notices.csv').open(newline='', encoding='utf-8') as stream:
                rows = list(csv.DictReader(stream))
            self.assertTrue(all(row['reason'] == 'pinned_synthetic_notice' for row in rows))


if __name__ == '__main__':
    unittest.main()
