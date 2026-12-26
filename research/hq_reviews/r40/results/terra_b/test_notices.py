"""Изолированные проверки сообщений FE и защиты версии состояния"""

import copy
import json
from fractions import Fraction
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
s = types.ModuleType('r40_terra_b_notices_test')
s.__file__ = str(HERE / 'notices.py')
sys.modules[s.__name__] = s
exec(compile((HERE / 'notices.py').read_bytes(), s.__file__, 'exec'), s.__dict__)


def encoded(data):
    return (json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')


def next_row(snapshot, model):
    return next(row for row in snapshot['next'] if row['model'] == model)


def change_account(snapshot, model, change):
    account = json.loads(snapshot['accounts'][model])
    change(account)
    account['sha256'] = s.snapshot_digest(account)
    raw = encoded(account)
    snapshot['accounts'][model] = raw
    row = next_row(snapshot, model)
    row['account_sha256'] = s.digest(raw)
    row['snapshot_sha256'] = account['sha256']


def change_queue(snapshot, model, change):
    queue = json.loads(snapshot['queues'][model])
    change(queue)
    raw = encoded(queue)
    snapshot['queues'][model] = raw
    next_row(snapshot, model)['queue_sha256'] = s.digest(raw)


class NoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = s.load_snapshot(ROOT)

    def setUp(self):
        self.snapshot = {key: value if key == 'legacy' else copy.deepcopy(value)
                         for key, value in self.source.items()}
        self.notices = s.assemble(self.snapshot)

    def assert_stop(self, rows=None, snapshot=None):
        rows = self.notices if rows is None else rows
        snapshot = self.snapshot if snapshot is None else snapshot
        before_rows = copy.deepcopy(rows)
        before_state = {key: copy.deepcopy(value) for key, value in snapshot.items() if key != 'legacy'}
        with self.assertRaises(s.NoticeRefusal) as caught:
            s.validate_notices(rows, snapshot)
        self.assertEqual('STOP', caught.exception.status)
        self.assertEqual(before_rows, rows)
        self.assertEqual(before_state, {key: value for key, value in snapshot.items() if key != 'legacy'})

    def test_notice_contract_and_explicit_zero_right(self):
        amounts = {'H': '68.25', 'B': '0', 'M': '64.35'}
        for row in self.notices:
            self.assertEqual(list(s.NOTICE_FIELDS), list(row))
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            self.assertEqual((row['security_id'], row['origin'], row['planned_date'], row['session']),
                             (*s.FE, s.PLAN, s.SESSION))
            self.assertEqual(amounts[row['model']], row['claim_usd'])
            self.assertEqual(('UNKNOWN', 'UNKNOWN'), (row['actual_credit'], row['actual_available']))
            self.assertEqual(s.digest(self.snapshot['accounts'][row['model']]), row['account_sha256'])
            self.assertEqual(s.digest(self.snapshot['queues'][row['model']]), row['queue_sha256'])
        self.assertTrue(s.validate_notices(self.notices, self.snapshot))

    def test_duplicate_key_stops_complete_package(self):
        self.notices.append(copy.deepcopy(self.notices[1]))
        self.assert_stop()

    def test_swapped_books_stop_even_when_amounts_look_valid(self):
        self.notices[0]['model'], self.notices[2]['model'] = self.notices[2]['model'], self.notices[0]['model']
        self.assert_stop()

    def test_later_event_stops(self):
        self.notices[0]['origin'] = '2020-03-03'
        self.assert_stop()
        self.notices = s.assemble(self.snapshot)
        self.snapshot['between'][0]['origin'] = '2020-03-03'
        self.assert_stop()

    def test_missing_required_field_stops(self):
        for field in s.NOTICE_FIELDS:
            with self.subTest(field=field):
                rows = copy.deepcopy(self.notices)
                del rows[1][field]
                self.assert_stop(rows)

    def test_known_actual_is_not_a_plan(self):
        self.notices[0]['actual_credit'] = '2020-03-02'
        self.assert_stop()

    def test_sale_of_position_does_not_change_older_entitlement(self):
        old = copy.deepcopy(self.notices)
        def sell_artificially(account):
            account['positions'] = [p for p in account['positions'] if p[0] != s.FE[0]]
        change_account(self.snapshot, 'H', sell_artificially)
        new = s.assemble(self.snapshot)
        self.assertEqual(old[0]['claim_usd'], new[0]['claim_usd'])
        self.assertEqual(old[0]['queue_sha256'], new[0]['queue_sha256'])
        self.assertNotEqual(old[0]['account_sha256'], new[0]['account_sha256'])
        self.assert_stop(old)
        self.assertTrue(s.validate_notices(new, self.snapshot))

    def test_old_notice_rejected_when_any_full_bytes_change(self):
        for model in s.MODELS:
            for kind in ('accounts', 'queues'):
                with self.subTest(model=model, kind=kind):
                    snap = {key: value if key == 'legacy' else copy.deepcopy(value)
                            for key, value in self.source.items()}
                    old = s.assemble(snap)
                    snap[kind][model] += b' '
                    nxt = next_row(snap, model)
                    nxt['account_sha256' if kind == 'accounts' else 'queue_sha256'] = s.digest(snap[kind][model])
                    new = s.assemble(snap)
                    self.assert_stop(old, snap)
                    self.assertTrue(s.validate_notices(new, snap))
                    self.assertEqual(old[s.MODELS.index(model)]['claim_usd'], new[s.MODELS.index(model)]['claim_usd'])

    def test_raw_changed_without_matching_next_is_rejected(self):
        self.snapshot['queues']['H'] += b' '
        self.assert_stop()

    def test_corrupt_inner_snapshot_is_rejected(self):
        account = json.loads(self.snapshot['accounts']['H'])
        account['positions'] = []
        raw = encoded(account)
        self.snapshot['accounts']['H'] = raw
        next_row(self.snapshot, 'H')['account_sha256'] = s.digest(raw)
        self.assert_stop()

    def test_missing_zero_right_is_not_zero_substitution(self):
        def remove(account):
            account['rights'] = [r for r in account['rights'] if (r['security_id'], r['origin']) != s.FE]
        change_account(self.snapshot, 'B', remove)
        self.assert_stop()

    def test_missing_zero_right_in_queue_is_not_zero_substitution(self):
        def remove(queue):
            rights = queue['ledger_state']['rights']
            rights[:] = [r for r in rights if (r['security_id'], r['origin']) != s.FE]
        change_queue(self.snapshot, 'B', remove)
        self.assert_stop()

    def test_completed_right_cannot_produce_a_new_notice(self):
        old = copy.deepcopy(self.notices)
        def close_account(account):
            account['rights'] = [r for r in account['rights'] if (r['security_id'], r['origin']) != s.FE]
            account['paid_rights'].append(list(s.FE))
            account['cash'] = str(Fraction(account['cash']) + Fraction('68.25'))
        def close_queue(queue):
            right = next(r for r in queue['ledger_state']['rights'] if (r['security_id'], r['origin']) == s.FE)
            right.update(status='PAID', paid_date='2020-02-28',
                         actual_credit='2020-02-28', cash_available='2020-02-28')
        change_account(self.snapshot, 'H', close_account)
        change_queue(self.snapshot, 'H', close_queue)
        self.assert_stop(old)
        with self.assertRaises(s.NoticeRefusal) as caught:
            s.assemble(self.snapshot)
        self.assertEqual('STOP', caught.exception.status)

    def test_closed_and_open_duplicate_is_rejected(self):
        def duplicate(queue):
            rights = queue['ledger_state']['rights']
            row = copy.deepcopy(next(r for r in rights if (r['security_id'], r['origin']) == s.FE))
            row.update(status='PAID', paid_date='2020-03-02', actual_credit='2020-03-02')
            rights.append(row)
        change_queue(self.snapshot, 'B', duplicate)
        self.assert_stop()

    def test_altered_event_signature_is_rejected(self):
        def change(queue):
            right = next(r for r in queue['ledger_state']['rights'] if (r['security_id'], r['origin']) == s.FE)
            next(pair for pair in right['source_signature'] if pair[0] == 'event_type')[1] = 'split'
        change_queue(self.snapshot, 'H', change)
        self.assert_stop()

    def test_source_mode_status_and_amount_are_checked(self):
        for mode, field, value in (('STRICT', 'status', 'PASS'),
                                   ('KEEP', 'spendable_delta_next_usd', '1'),
                                   ('PLAN_CLOSE', 'spendable_delta_today_usd', '68.25'),
                                   ('PLAN_CLOSE', 'claim_usd', '1')):
            with self.subTest(mode=mode, field=field):
                snap = {key: value if key == 'legacy' else copy.deepcopy(value)
                        for key, value in self.source.items()}
                row = next(r for r in snap['fe_check'] if r['model'] == 'H' and r['mode'] == mode)
                row[field] = value
                self.assert_stop(snapshot=snap)

    def test_order_does_not_bind_by_row_number(self):
        for name in ('schedule', 'next', 'fe_check'):
            self.snapshot[name].reverse()
        self.notices.reverse()
        self.assertTrue(s.validate_notices(self.notices, self.snapshot))
        self.assertEqual(['H', 'B', 'M'], [r['model'] for r in s.assemble(self.snapshot)])

    def test_all_pinned_files_missing_or_changed_fail(self):
        original = Path.read_bytes
        for path in s.PINS:
            target = ROOT / path
            def changed(p):
                raw = original(p)
                return raw + b' ' if p == target else raw
            def missing(p):
                if p == target:
                    raise FileNotFoundError(path)
                return original(p)
            with self.subTest(path=path, kind='changed'), patch.object(Path, 'read_bytes', changed):
                with self.assertRaises(s.NoticeRefusal) as caught:
                    s.load_snapshot(ROOT)
                self.assertEqual('STOP', caught.exception.status)
                self.assertEqual('input_hash_mismatch:' + path, caught.exception.reason)
            with self.subTest(path=path, kind='missing'), patch.object(Path, 'read_bytes', missing):
                with self.assertRaises(s.NoticeRefusal) as caught:
                    s.load_snapshot(ROOT)
                self.assertEqual('UNKNOWN', caught.exception.status)
                self.assertEqual('input_unavailable:' + path, caught.exception.reason)

    def test_between_parser_receives_header_and_fe_only(self):
        raw = (ROOT / s.BETWEEN).read_bytes()
        first = raw.find(b'\n')
        second = raw.find(b'\n', first + 1)
        self.assertGreater(second, first)
        expected = raw[:second + 1]
        legacy = self.source['legacy']
        original = legacy._csv
        seen = []
        def recording(payload):
            seen.append(payload)
            return original(payload)
        with patch.object(s, '_legacy', return_value=legacy), patch.object(legacy, '_csv', side_effect=recording):
            s.load_snapshot(ROOT)
        self.assertIn(expected, seen)
        self.assertNotIn(raw, seen)
        self.assertEqual(4, len(seen))

    def test_unrelated_future_bytes_not_parsed_and_fe_must_be_unique(self):
        raw = (ROOT / s.BETWEEN).read_bytes()
        first = raw.find(b'\n') + 1
        second = raw.find(b'\n', first) + 1
        header, fe = raw[:first], raw[first:second]
        poison = b'\xff,"unclosed-future-record\n'
        self.assertEqual(self.source['between'], s._fe_csv(header + poison + fe, self.source['legacy']))
        for data in (header + poison, header + fe + poison + fe):
            with self.subTest(kind='missing' if data == header + poison else 'duplicate'):
                with self.assertRaises(s.NoticeRefusal) as caught:
                    s._fe_csv(data, self.source['legacy'])
                self.assertEqual('STOP', caught.exception.status)

    def test_only_allowed_inputs_read_and_unchanged(self):
        original = Path.read_bytes
        reads = []
        def recorded(path):
            reads.append(path.relative_to(ROOT).as_posix())
            return original(path)
        before = {path: (ROOT / path).read_bytes() for path in s.PINS}
        with patch.object(Path, 'read_bytes', recorded):
            result = s.compute(ROOT)
        self.assertEqual(set(s.PINS), set(reads))
        self.assertEqual(len(s.PINS), len(reads))
        self.assertEqual(before, {path: (ROOT / path).read_bytes() for path in s.PINS})
        self.assertEqual(s.PINS, {r['path']: r['sha256'] for r in result['input_versions']})


if __name__ == '__main__':
    unittest.main()
