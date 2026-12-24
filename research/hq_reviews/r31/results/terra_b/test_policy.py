"""Изолированные проверки диагностики прав, без выпуска снимков или торгов"""

import base64
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT / 'research/hq_reviews/r29/results/terra_b'))
sys.path.insert(0, str(HERE))
import fixtures29
import policy


DTE = 'CUSIP.233331107'
ETR = 'CUSIP.29364G103'
MRK = 'CUSIP.58933Y105'
PFE = 'CUSIP.717081103'
T = 'CUSIP.00206R102'
VRSK = 'CUSIP.92345Y106'
EXPECTED = {
    ('2020-02-28', '2020-03-13', DTE, 'dividends'),
    ('2020-03-31', '2020-04-08', T, 'dividends'),
    ('2020-04-30', '2020-05-06', ETR, 'dividends'),
    ('2020-05-29', '2020-06-12', DTE, 'dividends'),
    ('2020-05-29', '2020-06-12', MRK, 'dividends'),
    ('2020-06-30', '2020-07-09', T, 'dividends'),
    ('2020-07-31', '2020-08-12', ETR, 'dividends'),
    ('2020-08-31', '2020-09-14', MRK, 'dividends'),
    ('2020-08-31', '2020-09-18', DTE, 'dividends'),
    ('2020-09-30', '2020-10-08', T, 'dividends'),
    ('2020-10-30', '2020-11-10', ETR, 'dividends'),
    ('2020-10-30', '2020-11-17', PFE, 'splits'),
    ('2020-11-30', '2020-12-14', MRK, 'dividends'),
    ('2020-11-30', '2020-12-18', DTE, 'dividends'),
}


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def call_inputs(case):
    packet = json.loads(case['evidence'])
    queue = base64.b64decode(packet['checkpoint_b64'], validate=True)
    positions = base64.b64decode(packet['position_b64'], validate=True)
    phase = base64.b64decode(packet['phase_b64'], validate=True)
    day = encode(dict(slot=case['slot'], date=packet['session'],
                      previous_date=json.loads(queue)['asof'],
                      account_sha256=sha(b'isolated caller account only'), queue_sha256=sha(queue),
                      positions_sha256=sha(positions), phase_sha256=sha(phase)))
    return dict(root=ROOT, slot=copy.deepcopy(case['slot']), date=packet['session'],
                queue=queue, positions=positions, phase=phase, day=day, day_sha256=sha(day))


def edit_day(args, mutate):
    changed = copy.deepcopy(args)
    day = json.loads(changed['day'])
    mutate(day)
    changed['day'] = encode(day)
    changed['day_sha256'] = sha(changed['day'])
    return changed


def edit_input(args, name, mutate):
    changed = copy.deepcopy(args)
    value = json.loads(changed[name])
    mutate(value)
    changed[name] = encode(value)
    return edit_day(changed, lambda day: day.update({name + '_sha256': sha(changed[name])}))


def explain(case, args=None, *, evidence=None, evidence_sha256=None):
    args = call_inputs(case) if args is None else args
    evidence = case['evidence'] if evidence is None else evidence
    evidence_sha256 = case['evidence_sha256'] if evidence_sha256 is None else evidence_sha256
    return policy.illustrate(**args, evidence=evidence, evidence_sha256=evidence_sha256)


def by_security(rows):
    result = {row['security_id']: row for row in rows}
    if len(result) != len(rows):
        raise AssertionError('повторный ключ security_id в одной сессии')
    return result


class PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.june_zero = fixtures29.case(ROOT, '2020-05-29', '2020-06-12',
                                        quantities={'2020-06-12': {VRSK: 3}})
        cls.june_held = fixtures29.case(ROOT, '2020-05-29', '2020-06-12',
                                        quantities={'2020-06-12': {VRSK: 3, MRK: 1}})
        cls.t_good = fixtures29.case(ROOT, '2020-09-30', '2020-10-08')
        cls.t_no_rule = fixtures29.case(ROOT, '2020-09-30', '2020-10-08', rule_kind='NONE')
        cls.t_future = fixtures29.case(ROOT, '2020-09-30', '2020-10-08', rule_kind='FUTURE_OBSERVATION')
        cls.t_held = fixtures29.case(ROOT, '2020-09-30', '2020-10-08',
                                     quantities={'2020-10-08': {T: 1}})
        cls.pfe_zero = fixtures29.case(ROOT, '2020-10-30', '2020-11-17')
        cls.quiet = fixtures29.case(ROOT, '2019-12-31', '2020-01-03')
        ctx = fixtures29._context(ROOT)
        old = ctx.bundle.fixtures.synthetic_right(ctx.bundle.catalog, '2020-10-30', '2020-11-05',
                                                   '2020-11-16', PFE, '0.38', '2020-12-01', 2)
        cls.pfe_positive_old = fixtures29.case(ROOT, '2020-10-30', '2020-11-17', checkpoint=old['checkpoint'])
        empty, _ = ctx.bundle.fixtures.empty_before(ctx.bundle.catalog, 'H', '2020-10-30', '2020-11-17')
        cls.pfe_missing_old = fixtures29.case(ROOT, '2020-10-30', '2020-11-17', checkpoint=empty)
        wrong = ctx.bundle.fixtures.synthetic_right(ctx.bundle.catalog, '2020-10-30', '2020-11-05',
                                                    '2020-11-16', PFE, '0.37', '2020-12-01', 2)
        cls.pfe_wrong_rate = fixtures29.case(ROOT, '2020-10-30', '2020-11-17', checkpoint=wrong['checkpoint'])

    def assert_no_authorization(self, output, mode):
        self.assertEqual(output['mode'], mode)
        self.assertEqual(output['authorization'], 'NOT_GRANTED')
        self.assertEqual(output['account_action'], 'STOP')

        def walk(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    self.assertNotIn(key, ('checkpoint', 'checkpoint_sha256', 'snapshot', 'evidence',
                                           'evidence_sha256', 'event_feed'))
                    walk(child)
            elif isinstance(value, (tuple, list)):
                for child in value:
                    walk(child)
        walk(output)

    def classify(self, case):
        result = policy.classify(**call_inputs(case))
        self.assert_no_authorization(result, 'CLOSED')
        return result

    def illustration(self, case, args=None, **options):
        result = explain(case, args, **options)
        self.assert_no_authorization(result, 'TEST_ONLY')
        return result

    def test_all_14_original_keys_stay_stopped(self):
        seen = set()
        for signal, day in sorted({(signal, day) for signal, day, _, _ in EXPECTED}):
            with self.subTest(signal=signal, day=day):
                case = fixtures29.case(ROOT, signal, day)
                output = self.classify(case)
                self.assertEqual(output['input_status'], 'VALID')
                self.assertEqual(output['last_closed_date'], json.loads(call_inputs(case)['queue'])['asof'])
                for row in output['conditions']:
                    self.assertEqual((row['path'], row['model'], row['signal'], row['date'], row['origin']),
                                     ('nominal', 'H', signal, day, day))
                    self.assertEqual(row['source_status'], 'STOP')
                    self.assertEqual(row['dependency_status'], 'STOP')
                    self.assertEqual(row['quantity'], 0)
                    self.assertIsInstance(row['missing_data'], list)
                    self.assertTrue(row['missing_data'])
                    seen.add((row['signal'], row['date'], row['security_id'], row['event_type']))
        self.assertEqual(seen, EXPECTED)

    def test_zero_and_one_current_share_are_not_admission(self):
        zero = self.classify(self.june_zero)
        held = self.classify(self.june_held)
        z, h = by_security(zero['conditions']), by_security(held['conditions'])
        self.assertEqual(set(z), {DTE, MRK})
        self.assertEqual((z[DTE]['quantity'], z[MRK]['quantity'], h[MRK]['quantity']), (0, 0, 1))
        self.assertEqual(z[MRK]['quantity_proof_sha256'], sha(call_inputs(self.june_zero)['positions']))
        self.assertEqual(h[MRK]['quantity_proof_sha256'], sha(call_inputs(self.june_held)['positions']))
        self.assertTrue(all(row['source_status'] == 'STOP' and row['dependency_status'] == 'STOP'
                            for row in [*z.values(), *h.values()]))
        for row in [*z.values(), *h.values()]:
            self.assertEqual((row['candidate_amount_usd'], row['alternative_date'], row['planned_date'],
                              row['terms_known_by_session']), ('UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'))
        self.assertNotEqual(z[MRK]['quantity_proof_sha256'], h[MRK]['quantity_proof_sha256'])

    def test_unknown_or_incomplete_inventory_never_becomes_zero(self):
        base = call_inputs(self.june_zero)
        edits = [lambda d: d['positions'][MRK].update(quantity=None),
                 lambda d: d['positions'].pop(MRK),
                 lambda d: d.update(complete=False),
                 lambda d: d['positions'][MRK].update(quantity=-1)]
        for edit in edits:
            with self.subTest(edit=edit):
                output = policy.classify(**edit_input(base, 'positions', edit))
                self.assert_no_authorization(output, 'CLOSED')
                self.assertEqual(output['input_status'], 'STOP')
                self.assertTrue(output['conditions'])
                self.assertTrue(all(row['quantity'] == 'UNKNOWN' and row['dependency_status'] == 'UNKNOWN'
                                    for row in output['conditions']))

    def test_test_only_proof_can_describe_no_new_cash_without_authorizing_account(self):
        out = self.illustration(self.june_zero)
        rows = by_security(out['test_results'])
        self.assertEqual(set(rows), {DTE, MRK})
        self.assertTrue(all(row['source_status'] == 'STOP'
                            and row['diagnostic_status'] == 'NO_NEW_CASH_CONDITIONAL' for row in rows.values()))

    def test_test_only_positive_mrk_stops_and_does_not_apply_other_event(self):
        out = self.illustration(self.june_held)
        rows = by_security(out['test_results'])
        self.assertEqual(rows[MRK]['quantity'], 1)
        self.assertEqual(rows[MRK]['source_status'], 'STOP')
        self.assertEqual(rows[MRK]['diagnostic_status'], 'STOP')

    def test_both_june_flags_remain_stop_if_one_proof_is_missing(self):
        case = fixtures29.case(ROOT, '2020-05-29', '2020-06-12',
                               quantities={'2020-06-12': {VRSK: 3}}, omitted={MRK})
        out = self.illustration(case)
        rows = by_security(out['test_results'])
        self.assertEqual(set(rows), {DTE, MRK})
        self.assertEqual(rows[MRK]['diagnostic_status'], 'STOP')
        self.assertTrue(all(row['source_status'] == 'STOP' for row in rows.values()))

    def test_zero_needs_verified_cash_basis_and_complete_related_positions(self):
        context = fixtures29._context(ROOT)
        for field in ('basis_complete', 'cash_only', 'links_complete', 'missing_related_position'):
            with self.subTest(field=field):
                packet = json.loads(self.june_zero['evidence'])
                record = next(item for item in packet['proofs'] if item['key'][3] == MRK)
                envelope = json.loads(base64.b64decode(record['r28_evidence_b64'], validate=True))
                inner = json.loads(base64.b64decode(envelope['r27_proof_b64'], validate=True))
                if field == 'missing_related_position':
                    inner['linked_ids'].append('CUSIP.999999999')
                else:
                    inner[field] = False
                raw, pin = context.producer.make_evidence(context.bundle, tuple(record['key']),
                                                         packet['queue_sha256'], packet['position_pins'], encode(inner))
                record['r28_evidence_b64'] = base64.b64encode(raw).decode('ascii')
                record['r28_evidence_sha256'] = pin
                modified = encode(packet)
                out = self.illustration(self.june_zero, evidence=modified, evidence_sha256=sha(modified))
                row = by_security(out['test_results'])[MRK]
                self.assertEqual(row['quantity'], 0)
                self.assertEqual(row['source_status'], 'STOP')
                self.assertEqual(row['diagnostic_status'], 'STOP')

    def test_t_requires_zero_on_both_possible_dates_without_future_observation(self):
        good = self.illustration(self.t_good)
        self.assertEqual(by_security(good['test_results'])[T]['diagnostic_status'], 'NO_NEW_CASH_CONDITIONAL')
        for case in (self.t_no_rule, self.t_future):
            with self.subTest(rule=json.loads(case['evidence'])['future_rule']):
                out = self.illustration(case)
                self.assertIn(by_security(out['test_results'])[T]['diagnostic_status'], ('STOP', 'UNKNOWN'))
        out = self.illustration(self.t_held)
        self.assertEqual(by_security(out['test_results'])[T]['diagnostic_status'], 'STOP')

    def test_t_current_zero_alone_does_not_prove_alternative_zero(self):
        row = by_security(self.classify(self.t_good)['conditions'])[T]
        self.assertEqual(row['quantity'], 0)
        self.assertEqual(row['dependency_status'], 'STOP')
        self.assertTrue(row['missing_data'])
        self.assertNotEqual(row['related_securities_status'], 'PROVEN_COMPLETE')

    def test_pfe_old_right_remains_visible_and_basis_stopped(self):
        for case, expected_q, expected_amount in ((self.pfe_zero, 0, '0'), (self.pfe_positive_old, 2, '0.76')):
            with self.subTest(old_q=expected_q):
                baseline = self.classify(case)
                row = by_security(baseline['conditions'])[PFE]
                self.assertEqual((row['event_type'], row['quantity'], row['source_status'], row['dependency_status']),
                                 ('splits', 0, 'STOP', 'STOP'))
                old = [right for right in row['old_open_rights']
                       if right['security_id'] == PFE and right['origin'] == '2020-11-05']
                self.assertEqual(len(old), 1)
                self.assertEqual((old[0]['quantity_before'], old[0]['amount_usd'], old[0]['scheduled_date']),
                                 (expected_q, expected_amount, '2020-12-01'))
                self.assertEqual(row['pfe_prior_right_check'], 'MATCHES_PINNED_TERMS')
                self.assertEqual(row['related_securities_status'], 'UNKNOWN')
                test = self.illustration(case)
                self.assertEqual(by_security(test['test_results'])[PFE]['diagnostic_status'], 'STOP')

    def test_pfe_missing_or_changed_old_right_remains_stopped_and_visible(self):
        for case, status, reason in ((self.pfe_missing_old, 'MISSING_FROM_QUEUE', 'pfe_prior_right_missing_from_queue'),
                                     (self.pfe_wrong_rate, 'DIFFERS_FROM_PINNED_SOURCE', 'pfe_prior_right_terms_mismatch')):
            with self.subTest(status=status):
                out = self.classify(case)
                row = by_security(out['conditions'])[PFE]
                self.assertEqual((out['input_status'], out['reason'], out['last_closed_date']),
                                 ('STOP', reason, '2020-11-16'))
                self.assertEqual((row['quantity'], row['pfe_prior_right_check'], row['dependency_status']),
                                 (0, status, 'STOP'))
                self.assertTrue(any('05.11' in item for item in row['missing_data']))
                test = self.illustration(case)
                self.assertEqual(by_security(test['test_results'])[PFE]['diagnostic_status'], 'STOP')
        row = by_security(self.classify(self.pfe_wrong_rate)['conditions'])[PFE]
        self.assertTrue(any(right['amount_usd'] == '0.74' for right in row['old_open_rights']))

    def test_closed_api_reports_synthetic_scope_independent_of_reference_text(self):
        args = edit_input(call_inputs(self.june_zero), 'positions', lambda doc: doc.update(evidence_ref='COMPLETE_SNAPSHOT'))
        out = policy.classify(**args)
        self.assertEqual(out['input_scope'], 'SYNTHETIC')
        for row in out['conditions']:
            self.assertEqual((row['quantity_scope'], row['old_rights_scope']), ('SYNTHETIC', 'SYNTHETIC'))
        args['queue'] += b' '
        rejected = policy.classify(**args)
        self.assertEqual(rejected['input_scope'], 'UNKNOWN')
        for row in rejected['conditions']:
            self.assertEqual((row['quantity_scope'], row['old_rights_scope']), ('UNKNOWN', 'UNKNOWN'))

    def test_refused_inputs_do_not_turn_unknown_or_existing_old_rights_into_empty_inventory(self):
        invalid_position = call_inputs(self.pfe_positive_old)
        invalid_position['positions'] += b' '
        output = policy.classify(**invalid_position)
        self.assert_no_authorization(output, 'CLOSED')
        row = by_security(output['conditions'])[PFE]
        old = row['old_open_rights']
        self.assertIsInstance(old, list)
        self.assertTrue(any(right['security_id'] == PFE and right['origin'] == '2020-11-05'
                            and right['amount_usd'] == '0.76' for right in old))
        invalid_queue = call_inputs(self.pfe_positive_old)
        invalid_queue['queue'] += b' '
        output = policy.classify(**invalid_queue)
        self.assert_no_authorization(output, 'CLOSED')
        self.assertEqual(by_security(output['conditions'])[PFE]['old_open_rights'], 'UNKNOWN')

    def test_changed_day_queue_position_or_phase_pin_cannot_prove_quantity(self):
        baseline = call_inputs(self.june_zero)
        for name in ('day', 'queue', 'positions', 'phase'):
            with self.subTest(name=name):
                altered = copy.deepcopy(baseline)
                altered[name] += b' '
                out = policy.classify(**altered)
                self.assert_no_authorization(out, 'CLOSED')
                self.assertEqual(out['input_status'], 'STOP')
                if name == 'phase':
                    self.assertTrue(all(row['quantity'] == 0 and row['dependency_status'] == 'STOP'
                                        for row in out['conditions']))
                else:
                    self.assertTrue(all(row['quantity'] == 'UNKNOWN' and row['dependency_status'] == 'UNKNOWN'
                                        for row in out['conditions']))
                if name in ('positions', 'phase'):
                    self.assertEqual(out['last_closed_date'], '2020-06-11')
                else:
                    self.assertEqual(out['last_closed_date'], 'UNKNOWN')

    def test_modified_evidence_or_self_rehashed_future_rule_gives_no_conditional(self):
        original = self.june_zero['evidence']
        out = self.illustration(self.june_zero, evidence=original + b' ',
                                evidence_sha256=self.june_zero['evidence_sha256'])
        self.assertTrue(all(row['diagnostic_status'] in ('STOP', 'UNKNOWN') for row in out['test_results']))
        packet = json.loads(self.t_good['evidence'])
        packet['future_rule']['known_at'] = '2020-10-09'
        mutated = encode(packet)
        out = self.illustration(self.t_good, evidence=mutated, evidence_sha256=sha(mutated))
        self.assertIn(by_security(out['test_results'])[T]['diagnostic_status'], ('STOP', 'UNKNOWN'))

    def test_repinning_quantity_does_not_make_old_proof_valid(self):
        changed = edit_input(call_inputs(self.june_zero), 'positions',
                             lambda d: d['positions'][VRSK].update(quantity=7))
        out = self.illustration(self.june_zero, args=changed)
        self.assertTrue(all(row['diagnostic_status'] in ('STOP', 'UNKNOWN') for row in out['test_results']))

    def test_equal_input_bytes_from_another_path_do_not_validate_old_proof(self):
        args = call_inputs(self.june_zero)
        other = next(s for s in fixtures29._context(ROOT).slots
                     if (s['path'], s['model'], s['signal']) == ('zero', 'H', '2020-05-29'))
        args['slot'] = dict(other)
        args = edit_day(args, lambda doc: doc.update(slot=dict(other)))
        out = self.illustration(self.june_zero, args=args)
        self.assertTrue(out['test_results'])
        self.assertTrue(all(row['diagnostic_status'] in ('STOP', 'UNKNOWN') for row in out['test_results']))

    def test_date_and_pass_mismatch_do_not_reveal_quantity(self):
        baseline = call_inputs(self.june_zero)
        changed_date = copy.deepcopy(baseline)
        changed_date['date'] = '2020-06-11'
        invalid_path = edit_day(baseline, lambda d: d['slot'].update(path='zero'))
        for args in (changed_date, invalid_path):
            with self.subTest(args=args):
                try:
                    out = policy.classify(**args)
                except policy.PolicyStop as error:
                    self.assertEqual(error.status, 'STOP')
                else:
                    self.assertEqual(out['authorization'], 'NOT_GRANTED')
                    self.assertNotEqual(out['input_status'], 'VALID')
                    self.assertTrue(all(row['quantity'] == 'UNKNOWN' for row in out['conditions']))

    def test_bad_slot_reports_available_key_and_unknown_previous_date(self):
        args = call_inputs(self.june_zero)
        args['slot']['path'] = 'invalid'
        with self.assertRaises(policy.PolicyStop) as caught:
            policy.classify(**args)
        error = caught.exception
        self.assertEqual(error.status, 'STOP')
        self.assertTrue(error.reason)
        self.assertEqual(error.last_closed_date, 'UNKNOWN')
        self.assertEqual({name: error.key[name] for name in ('path', 'model', 'signal', 'date')},
                         dict(path='invalid', model='H', signal='2020-05-29', date='2020-06-12'))

    def test_plain_day_does_not_create_authorized_snapshot(self):
        output = policy.classify(**call_inputs(self.quiet))
        self.assertEqual(output['mode'], 'CLOSED')
        self.assertEqual(output['authorization'], 'NOT_GRANTED')
        self.assertEqual(output['conditions'], [])
        self.assertNotIn('checkpoint', output)
        self.assertNotIn('evidence', output)
        invalid = call_inputs(self.quiet)
        invalid['day'] += b' '
        stopped = policy.classify(**invalid)
        self.assertEqual((stopped['input_status'], stopped['account_action']), ('STOP', 'STOP'))
        self.assertEqual(stopped['key'], dict(path='nominal', model='H', signal='2019-12-31', date='2020-01-03'))
        invalid = call_inputs(self.quiet)
        invalid['phase'] += b' '
        stopped = policy.classify(**invalid)
        self.assertEqual((stopped['last_closed_date'], stopped['reason']), ('2020-01-02', 'phase_sha256_mismatch'))
        self.assertEqual(stopped['key'], dict(path='nominal', model='H', signal='2019-12-31', date='2020-01-03'))


if __name__ == '__main__':
    unittest.main()
