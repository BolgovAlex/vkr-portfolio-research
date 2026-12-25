"""Проверка формата передачи искусственного платежа и выходных таблиц"""

from fractions import Fraction
from pathlib import Path
import sys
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


if __name__ == '__main__':
    unittest.main()
