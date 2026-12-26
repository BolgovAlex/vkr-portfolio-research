"""Проверки поставщика искусственных извещений R35"""

import copy
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import notice


class NoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_path = ROOT / notice.FIXTURES
        if notice.sha(fixture_path.read_bytes()) != notice.INPUT_PINS[notice.FIXTURES]:
            raise AssertionError('fixtures_hash_mismatch')
        spec = importlib.util.spec_from_file_location('r35_test_fixture_source', fixture_path)
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        cls.encode = staticmethod(fixture.encode)
        inventory = (ROOT / notice.SYNTHETIC).read_bytes()
        if notice.sha(inventory) != notice.INPUT_PINS[notice.SYNTHETIC]:
            raise AssertionError('synthetic_hash_mismatch')
        cls.cases = json.loads(inventory)['cases']

    def assert_rejection(self, result, status='STOP'):
        self.assertEqual(result['status'], status)
        self.assertEqual((result['scope'], result['authorization']), ('SYNTHETIC', 'NOT_GRANTED'))
        self.assertTrue(result['reason'])
        self.assertNotIn('payment', result)
        self.assertEqual(set(result), {'status', 'reason', 'scope', 'authorization'})

    def test_three_pinned_notices_have_exact_seven_payment_fields(self):
        self.assertEqual([case['right']['model'] for case in self.cases], ['H', 'B', 'M'])
        for case in self.cases:
            with self.subTest(model=case['right']['model']):
                raw = self.encode(case['notice'])
                self.assertEqual(notice.sha(raw), case['notice_sha256'])
                right = copy.deepcopy(case['right'])
                original = copy.deepcopy(right)
                result = notice.provide(right, raw, case['notice_sha256'])
                self.assertEqual(result['status'], 'PASS')
                self.assertEqual((result['scope'], result['authorization']), ('SYNTHETIC', 'NOT_GRANTED'))
                payment = result['payment']
                self.assertEqual(set(payment), {'model', 'security_id', 'origin', 'planned', 'date',
                                                'amount_usd', 'reference'})
                self.assertTrue(all(type(value) is str for value in payment.values()))
                self.assertEqual(payment['date'], case['notice']['paid_date'])
                self.assertEqual(payment['amount_usd'], case['right']['amount_usd'])
                self.assertEqual(payment['reference'], case['notice']['reference'])
                self.assertEqual(right, original)

    def test_missing_document_is_unknown_but_explicit_zero_is_pass(self):
        for case in self.cases:
            self.assert_rejection(notice.provide(case['right'], None, case['notice_sha256']), 'UNKNOWN')
        case = self.cases[1]
        result = notice.provide(case['right'], self.encode(case['notice']), case['notice_sha256'])
        self.assertEqual((result['status'], result['payment']['amount_usd']), ('PASS', '0'))
        missing_amount = dict(case['notice'])
        del missing_amount['amount_usd']
        altered = self.encode(missing_amount)
        self.assert_rejection(notice.provide(case['right'], altered, notice.sha(altered)))

    def test_each_notice_field_is_bound_even_if_hash_is_recomputed(self):
        case = self.cases[0]
        alterations = {'scope': 'ARCHIVE', 'model': 'B', 'security_id': 'TEST.RIGHT.B',
                       'origin': '2020-02-19', 'planned': '2020-03-02', 'amount_usd': '12.6',
                       'kind': 'PAYMENT', 'paid_date': '2020-03-02', 'reference': 'TEST.REF.B'}
        for key, value in alterations.items():
            with self.subTest(field=key):
                changed = dict(case['notice'])
                changed[key] = value
                raw = self.encode(changed)
                result = notice.provide(case['right'], raw, notice.sha(raw))
                self.assert_rejection(result)
                self.assertEqual(result['reason'], 'independent_notice_pin_mismatch')
                self.assert_rejection(notice.provide(case['right'], raw, case['notice_sha256']))

    def test_independent_sha_must_belong_to_same_right(self):
        a, b = self.cases[:2]
        raw_a = self.encode(a['notice'])
        self.assert_rejection(notice.provide(b['right'], raw_a, a['notice_sha256']))
        self.assert_rejection(notice.provide(a['right'], raw_a, b['notice_sha256']))
        for invalid in (None, '', '0' * 64, a['notice_sha256'].upper(), 0):
            with self.subTest(expected_sha=invalid):
                self.assert_rejection(notice.provide(a['right'], raw_a, invalid))

    def test_duplicate_field_and_noncanonical_bytes_are_rejected(self):
        case = self.cases[0]
        raw = self.encode(case['notice'])
        repeated = raw.replace(b'{"amount_usd":"12.5",', b'{"amount_usd":"12.5","amount_usd":"12.5",', 1)
        self.assertNotEqual(raw, repeated)
        with self.assertRaisesRegex(ValueError, 'duplicate_json_field'):
            notice._decode(repeated)
        self.assert_rejection(notice.provide(case['right'], repeated, notice.sha(repeated)))
        self.assert_rejection(notice.provide(case['right'], repeated, case['notice_sha256']))
        spaced = json.dumps(case['notice'], sort_keys=True, indent=2).encode()
        self.assert_rejection(notice.provide(case['right'], spaced, notice.sha(spaced)))
        self.assert_rejection(notice.provide(case['right'], spaced, case['notice_sha256']))

    def test_omitted_and_extra_fields_in_notice_are_rejected(self):
        case = self.cases[0]
        for field in case['notice']:
            with self.subTest(missing=field):
                changed = dict(case['notice'])
                del changed[field]
                raw = self.encode(changed)
                self.assert_rejection(notice.provide(case['right'], raw, notice.sha(raw)))
        changed = dict(case['notice'], unlisted='value')
        raw = self.encode(changed)
        self.assert_rejection(notice.provide(case['right'], raw, notice.sha(raw)))

    def test_only_exact_manifest_right_is_accepted(self):
        case = self.cases[0]
        raw = self.encode(case['notice'])
        alternatives = {'scope': 'EXTERNAL', 'model': 'M', 'security_id': 'TEST.RIGHT.X',
                        'origin': '2020-02-19', 'planned': '2020-03-02', 'amount_usd': '12.50'}
        for field, value in alternatives.items():
            with self.subTest(field=field):
                changed = dict(case['right'])
                changed[field] = value
                self.assert_rejection(notice.provide(changed, raw, case['notice_sha256']))
        for value in (None, [], {}, dict(case['right'], other='value')):
            with self.subTest(right=value):
                self.assert_rejection(notice.provide(value, raw, case['notice_sha256']))
        foreign = dict(self.cases[2]['right'])
        self.assert_rejection(notice.provide(foreign, raw, case['notice_sha256']))

    def test_wrong_document_types_are_not_missing_documents(self):
        case = self.cases[0]
        for raw in ('', '', b'', bytearray(self.encode(case['notice'])), {}, 0):
            with self.subTest(raw_type=type(raw).__name__):
                self.assert_rejection(notice.provide(case['right'], raw, case['notice_sha256']))

    def test_each_input_pin_is_verified_on_every_call(self):
        case = self.cases[0]
        raw = self.encode(case['notice'])
        original_read = Path.read_bytes
        for path in notice.INPUT_PINS:
            with self.subTest(path=path):
                target = (ROOT / path).resolve()

                def tampered(file):
                    data = original_read(file)
                    return data + b' ' if file.resolve() == target else data

                with patch.object(Path, 'read_bytes', tampered):
                    result = notice.provide(case['right'], raw, case['notice_sha256'])
                self.assert_rejection(result)
                self.assertEqual(result['reason'], 'pinned_inventory_error')

    def test_missing_pinned_inventory_stops_without_a_payment(self):
        case = self.cases[0]
        raw = self.encode(case['notice'])
        original_read = Path.read_bytes
        target = (ROOT / notice.SYNTHETIC).resolve()

        def absent(file):
            if file.resolve() == target:
                raise FileNotFoundError('missing inventory')
            return original_read(file)

        with patch.object(Path, 'read_bytes', absent):
            self.assert_rejection(notice.provide(case['right'], raw, case['notice_sha256']))


if __name__ == '__main__':
    unittest.main()
