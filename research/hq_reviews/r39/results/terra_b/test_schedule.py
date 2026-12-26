"""Изолированные проверки календаря без движения счетов"""

import copy
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
s = types.ModuleType('r39_terra_b_schedule_test')
s.__file__ = str(HERE / 'schedule.py')
sys.modules[s.__name__] = s
exec(compile((HERE / 'schedule.py').read_bytes(), s.__file__, 'exec'), s.__dict__)


class ScheduleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = s.load_inputs(ROOT)

    def setUp(self):
        self.inputs = copy.deepcopy(self.inputs)

    def assert_stop(self):
        before = copy.deepcopy(self.inputs)
        with self.assertRaises(s.ScheduleRefusal) as caught:
            s.assemble(*self.inputs)
        self.assertEqual(caught.exception.status, 'STOP')
        self.assertEqual(self.inputs, before)

    def test_schedule_and_calendar(self):
        before = copy.deepcopy(self.inputs)
        result = s.assemble(*self.inputs)
        self.assertEqual(self.inputs, before)
        self.assertEqual([list(row) for row in result['schedule']], [list(s.OUTPUT_FIELDS)] * 3)
        self.assertEqual([row['model'] for row in result['schedule']], ['H', 'B', 'M'])
        self.assertEqual([row['claim_usd'] for row in result['schedule']], ['68.25', '0', '64.35'])
        for row in result['schedule']:
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            self.assertEqual((row['security_id'], row['origin'], row['planned_date'], row['session'],
                              row['actual_credit'], row['actual_available']),
                             (*s.FE, '2020-03-01', '2020-03-02', 'UNKNOWN', 'UNKNOWN'))
        self.assertEqual([list(row) for row in result['calendar']], [list(s.CALENDAR_FIELDS)] * 3)
        self.assertEqual([(r['origin'], r['planned_date'], r['previous_session'], r['next_session'])
                          for r in result['calendar']],
                         [('2020-06-04', '2020-06-20', '2020-06-19', '2020-06-22'),
                          ('2020-09-03', '2020-09-20', '2020-09-18', '2020-09-21'),
                          ('2020-12-03', '2020-12-20', '2020-12-18', '2020-12-21')])
        for row in result['calendar']:
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            self.assertEqual((row['security_id'], row['future_rights'], row['future_amount_usd']),
                             ('CUSIP.25746U109', 'UNKNOWN', 'UNKNOWN'))

    def test_order_independence(self):
        original = s.assemble(*self.inputs)
        between, calendar, gaps, accounts, queues = self.inputs
        between.reverse()
        calendar.reverse()
        gaps.reverse()
        for model in s.MODELS:
            accounts[model]['rights'].reverse()
            queues[model]['ledger_state']['rights'].reverse()
        self.assertEqual(s.assemble(*self.inputs), original)

    def test_missing_zero_right_is_stop(self):
        for location in ('account', 'queue'):
            with self.subTest(location=location):
                inputs = copy.deepcopy(self.inputs)
                if location == 'account':
                    rows = inputs[3]['B']['rights']
                else:
                    rows = inputs[4]['B']['ledger_state']['rights']
                rows[:] = [r for r in rows if (r['security_id'], r['origin']) != s.FE]
                with self.assertRaises(s.ScheduleRefusal) as caught:
                    s.assemble(*inputs)
                self.assertEqual(caught.exception.status, 'STOP')

    def test_swapped_models(self):
        self.inputs[3]['H'], self.inputs[3]['M'] = self.inputs[3]['M'], self.inputs[3]['H']
        self.assert_stop()

    def test_swapped_values_across_books(self):
        h = next(r for r in self.inputs[3]['H']['rights'] if (r['security_id'], r['origin']) == s.FE)
        m = next(r for r in self.inputs[3]['M']['rights'] if (r['security_id'], r['origin']) == s.FE)
        h['amount'], m['amount'] = m['amount'], h['amount']
        self.assert_stop()

    def test_swapped_event_keys(self):
        self.inputs[0][0]['origin'], self.inputs[0][1]['origin'] = self.inputs[0][1]['origin'], self.inputs[0][0]['origin']
        self.assert_stop()

    def test_shifted_date(self):
        self.inputs[0][0]['next_session'] = '2020-03-03'
        self.assert_stop()

    def test_duplicate_event(self):
        self.inputs[0].append(copy.deepcopy(self.inputs[0][0]))
        self.assert_stop()

    def test_duplicate_calendar_key_with_different_class(self):
        row = copy.deepcopy(next(r for r in self.inputs[1] if (r['security_id'], r['origin']) == s.FE))
        row['calendar_class'] = 'SAME_SESSION'
        self.inputs[1].append(row)
        self.assert_stop()

    def test_duplicate_gap_key_with_different_type(self):
        row = copy.deepcopy(next(r for r in self.inputs[2] if r['record_type'] == 'BETWEEN_EVENT'
                                 and (r['security_id'], r['origin']) == s.FE))
        row['record_type'] = 'UNEXPECTED'
        self.inputs[2].append(row)
        self.assert_stop()

    def test_duplicate_right(self):
        rows = self.inputs[4]['B']['ledger_state']['rights']
        rows.append(copy.deepcopy(next(r for r in rows if (r['security_id'], r['origin']) == s.FE)))
        self.assert_stop()

    def test_duplicate_right_with_closed_status(self):
        rows = self.inputs[4]['B']['ledger_state']['rights']
        closed = copy.deepcopy(next(r for r in rows if (r['security_id'], r['origin']) == s.FE))
        closed.update(status='PAID', paid_date='2020-03-02',
                      actual_credit='2020-03-02', cash_available='2020-03-03')
        rows.append(closed)
        self.assert_stop()

    def test_signature_identity_rate_and_status(self):
        changes = {
            'security_id': 'CUSIP.OTHER', 'origin': '2020-02-07', 'event_type': 'split',
            'unit': 'SHARES', 'scheduled_date': '2020-03-02', 'source_symbol': 'D',
            'source_status': 'CERTIFIED', 'admission': 'ACTUAL', 'basis_failure': True,
            'cash_failure': True, 'per_share_usd': '0.40', 'raw_cash_usd': '0.40',
            'raw_split_ratio': '2', 'v1_security_id': 'US.OTHER',
            'source_evidence': 'other-evidence', 'source_grade': 'primary-certified',
        }
        for field, value in changes.items():
            with self.subTest(field=field):
                inputs = copy.deepcopy(self.inputs)
                rows = inputs[4]['H']['ledger_state']['rights']
                right = next(r for r in rows if (r['security_id'], r['origin']) == s.FE)
                next(entry for entry in right['source_signature'] if entry[0] == field)[1] = value
                with self.assertRaises(s.ScheduleRefusal) as caught:
                    s.assemble(*inputs)
                self.assertEqual('STOP', caught.exception.status)

    def test_duplicate_signature_key(self):
        rows = self.inputs[4]['B']['ledger_state']['rights']
        right = next(r for r in rows if (r['security_id'], r['origin']) == s.FE)
        right['source_signature'].append(['event_type', 'split'])
        self.assert_stop()

    def test_source_actuals_are_unknown(self):
        fields = ('d20_issuer_paid_date', 'd20_issuer_paid_source', 'd20_account_credit_date_time',
                  'd20_account_credit_scope', 'd20_account_credit_source', 'd20_available_date_time',
                  'd20_available_amount', 'd20_available_currency', 'actual_account_credit',
                  'actual_cash_available')
        for record_type in ('BETWEEN_EVENT', 'OPEN_RIGHT'):
            for field in fields:
                with self.subTest(record_type=record_type, field=field):
                    inputs = copy.deepcopy(self.inputs)
                    row = next(r for r in inputs[2] if r['record_type'] == record_type
                               and (r['security_id'], r['origin']) == s.FE
                               and (record_type == 'BETWEEN_EVENT' or r['model'] == 'B'))
                    row[field] = '2020-03-02'
                    with self.assertRaises(s.ScheduleRefusal) as caught:
                        s.assemble(*inputs)
                    self.assertEqual('STOP', caught.exception.status)
        self.inputs[0][0]['issuer_day'] = '2020-03-02'
        self.assert_stop()

    def test_gap_status_and_amount_mismatch(self):
        row = next(r for r in self.inputs[2] if r['record_type'] == 'OPEN_RIGHT'
                   and (r['security_id'], r['origin']) == s.FE and r['model'] == 'H')
        row['open_amount_usd'] = '0'
        self.assert_stop()

    def test_gap_plan_evidence_mismatch(self):
        row = next(r for r in self.inputs[2] if r['record_type'] == 'OPEN_RIGHT'
                   and (r['security_id'], r['origin']) == s.FE and r['model'] == 'B')
        row['d20_planned_date'] = '2020-03-02'
        self.assert_stop()

    def test_queue_must_be_open(self):
        row = next(r for r in self.inputs[4]['B']['ledger_state']['rights']
                   if (r['security_id'], r['origin']) == s.FE)
        row['status'] = 'PAID'
        self.assert_stop()

    def test_paid_key_conflicts_with_open_right(self):
        self.inputs[3]['B']['paid_rights'].append(list(s.FE))
        self.assert_stop()

    def test_gaps_actual_status_must_remain_unknown(self):
        row = next(r for r in self.inputs[2] if r['record_type'] == 'BETWEEN_EVENT'
                   and (r['security_id'], r['origin']) == s.FE)
        row['actual_cash_available'] = '2020-03-02'
        self.assert_stop()

    def test_all_nine_hashes_and_missing_files(self):
        original = Path.read_bytes
        for path in s.INPUT_PINS:
            target = ROOT / path
            def changed(p):
                raw = original(p)
                return raw + b' ' if p == target else raw
            def missing(p):
                if p == target:
                    raise FileNotFoundError(path)
                return original(p)
            with self.subTest(path=path, kind='tampered'), patch.object(Path, 'read_bytes', changed):
                with self.assertRaises(s.ScheduleRefusal) as caught:
                    s.compute(ROOT)
                self.assertEqual(caught.exception.status, 'STOP')
                self.assertEqual(caught.exception.reason, 'input_hash_mismatch:' + path)
            with self.subTest(path=path, kind='missing'), patch.object(Path, 'read_bytes', missing):
                with self.assertRaises(s.ScheduleRefusal) as caught:
                    s.compute(ROOT)
                self.assertEqual(caught.exception.status, 'UNKNOWN')
                self.assertEqual(caught.exception.reason, 'input_unavailable:' + path)

    def test_compute_reads_only_nine_and_preserves_bytes(self):
        before = {p: (ROOT / p).read_bytes() for p in s.INPUT_PINS}
        original = Path.read_bytes
        used = []
        def recorded(p):
            used.append(p.relative_to(ROOT).as_posix())
            return original(p)
        with patch.object(Path, 'read_bytes', recorded):
            result = s.compute(ROOT)
        self.assertEqual(set(used), set(s.INPUT_PINS))
        self.assertEqual(len(used), 9)
        self.assertEqual(result['input_versions'], [{'path': p, 'sha256': d} for p, d in s.INPUT_PINS.items()])
        self.assertEqual(before, {p: (ROOT / p).read_bytes() for p in s.INPUT_PINS})


if __name__ == '__main__':
    unittest.main()
