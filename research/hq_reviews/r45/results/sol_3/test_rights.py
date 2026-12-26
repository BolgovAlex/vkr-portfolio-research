"""Проверки сроков прав и предложения о полноте событий"""

import copy
import csv
import hashlib
import io
import json
import tempfile
import types
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r45_sol_3_run_test')
run.__file__ = str(HERE / 'run.py')
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

FIELDS = (
    'model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256', 'security_id', 'origin',
    'planned_date', 'amount_usd', 'blocks_transition', 'actual_credit', 'actual_available',
)
FE = ('CUSIP.337932107', '2020-02-06')
SCOPE = {
    'market': 'US', 'calendar_ref': 'synthetic/calendar/v1',
    'window_start_exclusive': '2020-02-28', 'window_end_inclusive': '2020-03-02',
    'knowledge_cutoff': '2020-03-02T09:00:00-05:00', 'security_ids': ['TEST.A', 'TEST.B'],
    'event_types': ['DIVIDEND', 'SPLIT'],
}
EVENTS = [
    {'security_id': 'TEST.A', 'event_type': 'DIVIDEND', 'event_id': 'TEST-1', 'effective_date': '2020-03-02'},
    {'security_id': 'TEST.B', 'event_type': 'SPLIT', 'event_id': 'TEST-2', 'effective_date': '2020-03-02'},
]


def encoded(rows):
    handle = io.StringIO(newline='')
    writer = csv.DictWriter(handle, fieldnames=tuple(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return handle.getvalue().encode('utf-8')


def account_bytes(account):
    data = {field: value for field, value in account.items() if field != 'sha256'}
    encode = lambda value: json.dumps(value, sort_keys=True, ensure_ascii=False,
                                      separators=(',', ':')).encode('utf-8')
    return encode({**data, 'sha256': hashlib.sha256(encode(data)).hexdigest()})


def synthetic_attestation(rows):
    return {
        'scope': copy.deepcopy(SCOPE), 'source_ref': 'synthetic/source', 'source_version': 'v1',
        'source_as_of': '2020-03-02T08:30:00-05:00', 'source_sha256': 'a' * 64,
        'attestation_ref': 'synthetic/complete-v1', 'complete': True, 'event_count': len(rows),
        'event_keys_sha256': run.event_keys_hash(rows), 'empty_confirmed': not rows,
    }


class RightsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request, cls.files, cls.pins = run.load(ROOT)
        cls.rows = run.prepare_rights(cls.request, cls.files)

    def test_exact_contract_and_open_keys(self):
        self.assertEqual(len(self.rows), 18)
        self.assertEqual(Counter(row['model'] for row in self.rows), {'H': 6, 'B': 6, 'M': 6})
        self.assertEqual(Counter(row['blocks_transition'] for row in self.rows), {'YES': 3, 'NO': 15})
        self.assertEqual(sum(row['amount_usd'] == '0' for row in self.rows), 13)
        blocked = {r['model']: (r['security_id'], r['origin'], r['amount_usd']) for r in self.rows if r['blocks_transition'] == 'YES'}
        self.assertEqual(blocked, {'H': (*FE, '68.25'), 'B': (*FE, '0'), 'M': (*FE, '64.35')})
        previous = {tuple(r[f] for f in run.RIGHT_KEY): r for r in run.read_csv(self.files[run.R43_RIGHTS], 'r43')}
        for row in self.rows:
            self.assertEqual(tuple(row), FIELDS)
            self.assertTrue(all(isinstance(value, str) for value in row.values()))
            matching = previous[tuple(row[field] for field in run.RIGHT_KEY)]
            self.assertEqual({field: value for field, value in row.items() if field != 'blocks_transition'},
                             {field: value for field, value in matching.items() if field != 'action'})
            self.assertEqual((row['actual_credit'], row['actual_available']), ('UNKNOWN', 'UNKNOWN'))

    def test_all_timing_cases_leave_cash_unchanged_before_trades(self):
        cases = (
            ('2020-03-02', 'YES', 'TRADING_DAY', 'AT_BOUNDARY', 'NO'),
            ('2020-03-10', 'YES', 'TRADING_DAY', 'FUTURE', 'NO'),
            ('2020-02-28', 'YES', 'TRADING_DAY', 'OVERDUE', 'YES'),
            ('2020-03-01', 'NO', 'NON_TRADING_DAY', 'OVERDUE', 'YES'),
            ('2020-03-08', 'NO', 'NON_TRADING_DAY', 'FUTURE', 'NO'),
            ('UNKNOWN', 'UNKNOWN', 'UNPROVEN_DUE', 'UNKNOWN', 'UNKNOWN'),
            ('2020-03-02', 'UNKNOWN', 'UNPROVEN_DUE', 'UNKNOWN', 'UNKNOWN'),
        )
        for plan, calendar, situation, timing, block in cases:
            with self.subTest(plan=plan, calendar=calendar):
                result = run.classify_timing(plan, calendar, self.request['boundary'])
                self.assertEqual((result['situation'], result['timing'], result['blocks_transition']),
                                 (situation, timing, block))
                self.assertEqual(result['free_cash_delta_before_usd'], '0')

    def test_artificial_zero_right_has_same_blocking_behavior(self):
        path = run.ACCOUNTS['H']
        raw = json.loads(self.files[path])
        next(r for r in raw['rights'] if (r['security_id'], r['origin']) == FE)['amount'] = '0'
        changed_account = account_bytes(raw)
        new_sha = hashlib.sha256(changed_account).hexdigest()
        changed = {**self.files, path: changed_account}
        for source in (run.PRIOR, run.R43_RIGHTS, run.PREFLIGHT):
            rows = run.read_csv(self.files[source], source)
            for row in rows:
                if row['model'] == 'H':
                    if (row.get('security_id'), row.get('origin')) == FE:
                        row['amount_usd'] = '0'
                    if 'account_sha256' in row:
                        row['account_sha256'] = new_sha
            changed[source] = encoded(rows)
        out = run.prepare_rights(self.request, changed)
        row = next(r for r in out if (r['model'], r['security_id'], r['origin']) == ('H', *FE))
        self.assertEqual((row['amount_usd'], row['blocks_transition'], row['actual_available']), ('0', 'YES', 'UNKNOWN'))
        self.assertEqual(len(out), 18)

    def test_old_duplicate_and_paid_right_do_not_emit_action(self):
        rows = run.read_csv(self.files[run.PRIOR], 'prior')
        prior = next(r for r in rows if (r['model'], r['security_id'], r['origin']) == ('B', *FE))
        with self.assertRaisesRegex(run.Refusal, 'STOP: prior:duplicate_key'):
            run.prepare_rights(self.request, {**self.files, run.PRIOR: encoded(rows + [prior.copy()])})
        raw = json.loads(self.files[run.ACCOUNTS['B']])
        raw['paid_rights'].append(list(FE))
        changed = account_bytes(raw)
        binding = next(r for r in run.read_csv(self.files[run.PREFLIGHT], 'preflight') if r['model'] == 'B')
        binding['account_sha256'] = hashlib.sha256(changed).hexdigest()
        with self.assertRaisesRegex(run.Refusal, 'STOP: account:open_and_paid:B'):
            run.read_account(changed, binding)

    def test_reorder_does_not_change_table(self):
        changed = self.files.copy()
        for path in (run.PRIOR, run.R43_RIGHTS, run.PREFLIGHT):
            changed[path] = encoded(list(reversed(run.read_csv(self.files[path], path))))
        self.assertEqual(run.prepare_rights(self.request, changed), self.rows)

    def test_missing_and_modified_inputs_emit_no_partial_package(self):
        original = Path.read_bytes
        for path in self.pins:
            for case, status in (('missing', 'UNKNOWN'), ('modified', 'STOP')):
                with self.subTest(path=path, case=case), tempfile.TemporaryDirectory() as temp:
                    def read_fixture(file):
                        if file != ROOT / path:
                            return original(file)
                        if case == 'missing':
                            raise FileNotFoundError(path)
                        return original(file) + b' '

                    output = Path(temp) / 'out'
                    with patch.object(Path, 'read_bytes', read_fixture), self.assertRaises(run.Refusal) as caught:
                        run.build(ROOT, output)
                    self.assertEqual(caught.exception.status, status)
                    self.assertIn(path, str(caught.exception))
                    self.assertFalse(output.exists())

    def test_only_declared_role_inputs_and_current_unknown_status(self):
        original = Path.read_bytes
        allowed = {ROOT / path for path in self.pins}
        seen = []

        def tracked(path):
            if path.is_relative_to(ROOT):
                self.assertIn(path, allowed)
                seen.append(path)
            return original(path)

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'out'
            with patch.object(Path, 'read_bytes', tracked):
                run.build(ROOT, output)
            self.assertCountEqual(seen, allowed)
            coverage = json.loads((output / 'event_coverage.json').read_bytes())['current']
            self.assertEqual((coverage['event_coverage'], coverage['event_count'], coverage['authorization'],
                              coverage['transition'], coverage['price_reads']), ('UNKNOWN', 'UNKNOWN', 'NOT_GRANTED', 'STOP', 0))
            rules = json.loads((output / 'right_rules.json').read_bytes())
            self.assertEqual(rules['rules'], run.RULES)
            self.assertEqual(rules['post_trade_and_retry_rules'], 'PROPOSAL_ONLY_SEPARATE_APPROVAL_REQUIRED')
            self.assertEqual(run.read_csv((output / 'rights.csv').read_bytes(), 'rights'), self.rows)


class CoverageTests(unittest.TestCase):
    def test_empty_requires_complete_attestation_and_explicit_zero(self):
        self.assertEqual(run.assess_coverage(SCOPE, None, [])['event_coverage'], 'UNKNOWN')
        explicit = synthetic_attestation([])
        self.assertEqual(run.assess_coverage(SCOPE, explicit, []),
                         {'event_coverage': 'COMPLETE_EMPTY', 'event_count': 0, 'reason': 'STRUCTURAL_CHECK_ONLY'})
        self.assertEqual(run.assess_coverage(SCOPE, {**explicit, 'empty_confirmed': False}, [])['reason'],
                         'EMPTY_ASSERTION_MISMATCH')
        self.assertEqual(run.assess_coverage(SCOPE, {**explicit, 'event_count': False}, [])['event_coverage'], 'UNKNOWN')

    def test_incomplete_feed_wrong_scope_and_later_source_stay_unknown(self):
        packet = synthetic_attestation(EVENTS)
        variants = (
            ({**packet, 'complete': False}, EVENTS, 'ATTESTATION_SCOPE_OR_COVERAGE'),
            ({**packet, 'scope': {**SCOPE, 'security_ids': ['TEST.A']}}, EVENTS, 'ATTESTATION_SCOPE_OR_COVERAGE'),
            ({**packet, 'scope': {**SCOPE, 'event_types': ['DIVIDEND']}}, EVENTS, 'ATTESTATION_SCOPE_OR_COVERAGE'),
            (packet, EVENTS[:1], 'EVENT_COUNT_MISMATCH'),
            ({**packet, 'event_count': 1}, EVENTS[:1], 'EVENT_KEYS_HASH_MISMATCH'),
            ({**packet, 'source_as_of': '2020-03-02T09:01:00-05:00'}, EVENTS, 'SOURCE_PROVENANCE_OR_CUTOFF'),
        )
        for certificate, rows, reason in variants:
            with self.subTest(reason=reason):
                self.assertEqual(run.assess_coverage(SCOPE, certificate, rows),
                                 {'event_coverage': 'UNKNOWN', 'event_count': 'UNKNOWN', 'reason': reason})

    def test_duplicate_event_is_rejected_even_with_matching_count_and_hash(self):
        duplicate = [*EVENTS, {**EVENTS[0], 'effective_date': '2020-03-01'}]
        result = run.assess_coverage(SCOPE, synthetic_attestation(duplicate), duplicate)
        self.assertEqual((result['event_coverage'], result['reason']), ('UNKNOWN', 'DUPLICATE_EVENT_KEY'))

    def test_complete_nonempty_structure_is_order_independent(self):
        certificate = synthetic_attestation(EVENTS)
        self.assertEqual(run.assess_coverage(SCOPE, certificate, list(reversed(EVENTS))),
                         {'event_coverage': 'COMPLETE_NONEMPTY', 'event_count': 2, 'reason': 'STRUCTURAL_CHECK_ONLY'})
        out_of_scope = [{**EVENTS[0], 'effective_date': '2020-02-28'}, EVENTS[1]]
        self.assertEqual(run.assess_coverage(SCOPE, synthetic_attestation(out_of_scope), out_of_scope)['reason'],
                         'EVENT_OUTSIDE_SCOPE')


if __name__ == '__main__':
    unittest.main()
