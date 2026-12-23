"""Изолированные проверки одного перехода Terra B, не проверка реального счета."""

import base64
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
R29 = ROOT / 'research/hq_reviews/r29/results/terra_b'
sys.path.insert(0, str(R29))
sys.path.insert(0, str(HERE))
import fixtures29
import conditions
import session


DTE = 'CUSIP.233331107'
ETR = 'CUSIP.29364G103'
MRK = 'CUSIP.58933Y105'
PFE = 'CUSIP.717081103'
T = 'CUSIP.00206R102'
VRSK = 'CUSIP.92345Y106'

# Самостоятельная контрольная опись исходных остановок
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


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def inputs(case, *, synthetic=True):
    """Внешняя сторона заранее связывает искусственные входы, включая документ дня."""
    packet = json.loads(case['evidence'])
    queue = base64.b64decode(packet['checkpoint_b64'])
    positions = base64.b64decode(packet['position_b64'])
    phase = base64.b64decode(packet['phase_b64'])
    day = encode(dict(slot=case['slot'], date=packet['session'],
                      previous_date=json.loads(queue)['asof'],
                      account_sha256=digest(b'synthetic account controlled by the caller'),
                      queue_sha256=digest(queue), positions_sha256=digest(positions),
                      phase_sha256=digest(phase)))
    return dict(root=ROOT, slot=copy.deepcopy(case['slot']), day=day, day_sha256=digest(day),
                queue=queue, positions=positions, phase=phase, synthetic=synthetic,
                proof=case['evidence'] if synthetic else None,
                proof_sha256=case['evidence_sha256'] if synthetic else None)


def edit_document(args, edit):
    result = copy.deepcopy(args)
    value = json.loads(result['day'])
    edit(value)
    result['day'] = encode(value)
    result['day_sha256'] = digest(result['day'])
    return result


def edit_input(args, name, edit):
    result = copy.deepcopy(args)
    value = json.loads(result[name])
    edit(value)
    result[name] = encode(value)
    return edit_document(result, lambda doc: doc.update({f'{name}_sha256': digest(result[name])}))


def change_proof(args, edit, *, pin=True):
    result = copy.deepcopy(args)
    value = json.loads(result['proof'])
    edit(value)
    result['proof'] = encode(value)
    if pin:
        result['proof_sha256'] = digest(result['proof'])
    return result


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.june = fixtures29.case(ROOT, '2020-05-29', '2020-06-12',
                                   quantities={'2020-06-12': {VRSK: 3}})
        cls.held = fixtures29.case(ROOT, '2020-05-29', '2020-06-12',
                                   quantities={'2020-06-12': {MRK: 1, VRSK: 3}})
        cls.t_rule = fixtures29.case(ROOT, '2020-09-30', '2020-10-08')
        cls.t_none = fixtures29.case(ROOT, '2020-09-30', '2020-10-08', rule_kind='NONE')
        cls.t_future = fixtures29.case(ROOT, '2020-09-30', '2020-10-08', rule_kind='FUTURE_OBSERVATION')
        cls.pfe = fixtures29.case(ROOT, '2020-10-30', '2020-11-17')
        cls.quiet = fixtures29.case(ROOT, '2019-12-31', '2020-01-03')
        ctx = fixtures29._context(ROOT)
        old = ctx.bundle.fixtures.synthetic_right(ctx.bundle.catalog, '2020-05-29', '2020-06-02',
                    '2020-06-11', MRK, '0.61', '2020-06-12', 2)
        cls.old_right = fixtures29.case(ROOT, '2020-05-29', '2020-06-12', checkpoint=old['checkpoint'])

    def assert_rejected(self, args):
        """Проверка входов отказывает до создания снимка, с датой последнего закрытия."""
        with self.assertRaises(session.SessionStop) as caught:
            session.step(**args)
        error = caught.exception
        self.assertEqual(error.status, 'STOP')
        self.assertIsInstance(error.reason, str)
        self.assertTrue(error.reason)
        self.assertIsInstance(error.key, dict)
        self.assertEqual(error.key.get('model'), args['slot']['model'])
        self.assertEqual(error.key.get('signal'), args['slot']['signal'])
        self.assertIsInstance(error.last_closed_date, str)

    def assert_no_snapshot(self, args):
        try:
            output = session.step(**args)
        except session.SessionStop as error:
            self.assertEqual(error.status, 'STOP')
            self.assertTrue(error.reason)
            self.assertTrue(error.last_closed_date)
            return
        self.assertEqual(output['result']['status'], 'STOP')
        self.assertIsNone(output['result']['checkpoint'])
        self.assertIsNone(output['result']['checkpoint_sha256'])

    def test_june_one_session_reproduces_full_result_and_bound_r29_evidence(self):
        args = inputs(self.june)
        output = session.step(**args)
        result = output['result']
        self.assertEqual(result['status'], 'CONDITIONAL')
        self.assertEqual(result['last_closed_date'], '2020-06-12')
        self.assertEqual(conditions.result_sha256(result), conditions.result_sha256(self.june['result']))
        self.assertEqual(output['evidence'], self.june['evidence'])
        self.assertEqual(output['evidence_sha256'], self.june['evidence_sha256'])
        # Опорный хеш взят из входа, а не из проверяемого ответа
        rows = conditions.resolve(ROOT, args['slot'], digest(args['queue']), result,
                                  output['evidence'], self.june['evidence_sha256'])
        self.assertEqual({r['security_id'] for r in rows}, {DTE, MRK})
        self.assertTrue(all(r['source_status'] == 'STOP' and r['action_status'] == 'CONDITIONAL'
                            and r['actual_cash'] == 'UNKNOWN' for r in rows))
        event, = result['events']
        self.assertEqual((event['security_id'], event['type'], event['amount_usd']),
                         (VRSK, 'dividend_entitlement', '0.81'))
        term, = result['event_terms']
        self.assertEqual((term['planned'], term['per_share']), ('2020-06-30', '0.27'))

    def test_zero_skips_only_new_right_and_old_positive_right_is_paid(self):
        output = session.step(**inputs(self.old_right))
        result = output['result']
        self.assertEqual(result['status'], 'CONDITIONAL')
        payment, = [e for e in result['events'] if e['type'] == 'dividend_payment']
        self.assertEqual((payment['security_id'], payment['origin'], payment['amount_usd']),
                         (MRK, '2020-06-02', '1.22'))
        self.assertTrue(all(c['source_status'] == 'STOP' for c in result['conditions']))
        self.assertEqual(result['actual_cash_available'], 'UNKNOWN')

    def test_all_14_original_flags_remain_stop_without_exception(self):
        seen = set()
        for signal, day in sorted({(s, d) for s, d, _, _ in EXPECTED}):
            with self.subTest(signal=signal, day=day):
                case = fixtures29.case(ROOT, signal, day)
                output = session.step(**inputs(case, synthetic=False))
                result = output['result']
                self.assertEqual(result['status'], 'STOP')
                self.assertIsNone(result['checkpoint'])
                self.assertEqual(result['last_closed_date'], json.loads(inputs(case)['queue'])['asof'])
                for row in result['conditions']:
                    self.assertEqual(row['source_status'], 'STOP')
                    self.assertEqual(row['action'], 'STOP')
                    seen.add((row['signal'], row['date'], row['security_id'], row['event_type']))
        self.assertEqual(seen, EXPECTED)

    def test_held_mrk_blocks_whole_day(self):
        result = session.step(**inputs(self.held))['result']
        self.assertEqual(result['status'], 'STOP')
        self.assertIsNone(result['checkpoint'])
        self.assertEqual(result['events'], [])
        self.assertTrue(any(c['security_id'] == MRK and c['source_status'] == 'STOP'
                            and c['action'] == 'STOP' for c in result['conditions']))
        self.assertEqual(result['last_closed_date'], '2020-06-11')

    def test_same_day_is_atomic_when_one_of_two_source_proofs_is_missing(self):
        args = change_proof(inputs(self.june),
                            lambda packet: packet.update(proofs=[item for item in packet['proofs']
                                                                 if item['key'][3] != MRK]))
        result = session.step(**args)['result']
        self.assertEqual(result['status'], 'STOP')
        self.assertIsNone(result['checkpoint'])
        self.assertEqual(result['events'], [])
        self.assertEqual(result['last_closed_date'], '2020-06-11')
        actions = {c['security_id']: c['action'] for c in result['conditions']}
        self.assertEqual(actions[MRK], 'STOP')
        self.assertEqual(actions[DTE], 'NOT_APPLIED_DAY_STOP')

    def test_unknown_quantity_is_not_zero(self):
        args = edit_input(inputs(self.june), 'positions', lambda d: d['positions'][MRK].update(quantity=None))
        self.assert_no_snapshot(args)

    def test_zero_cannot_cancel_pfe_basis_even_with_zero_old_cash_right(self):
        args = inputs(self.pfe)
        old = json.loads(args['queue'])['ledger_state']['rights']
        self.assertTrue(any(r['security_id'] == PFE and r['origin'] == '2020-11-05' for r in old))
        result = session.step(**args)['result']
        self.assertEqual(result['status'], 'STOP')
        self.assertIsNone(result['checkpoint'])
        self.assertEqual(result['last_closed_date'], '2020-11-16')
        self.assertTrue(any(c['security_id'] == PFE and c['action'] == 'STOP' for c in result['conditions']))

    def test_t_two_dates_require_preknown_complete_inventory_rule(self):
        good = session.step(**inputs(self.t_rule))['result']
        self.assertEqual(good['status'], 'CONDITIONAL')
        self.assertTrue(any(c['security_id'] == T and c['action'] == 'SKIP_NEW_ACCRUAL_CONDITIONAL'
                            for c in good['conditions']))
        for case in (self.t_none, self.t_future):
            with self.subTest(rule=json.loads(case['evidence'])['future_rule']):
                self.assert_no_snapshot(inputs(case))

    def test_positive_t_stays_stop_despite_preknown_unchanged_rule(self):
        case = fixtures29.case(ROOT, '2020-09-30', '2020-10-08',
                               quantities={'2020-10-08': {T: 1}})
        packet = json.loads(case['evidence'])
        self.assertEqual(packet['future_rule']['kind'], 'SYNTHETIC_UNCHANGED_INVENTORY_V1')
        self.assertEqual(packet['future_rule']['through'], '2020-10-09')
        result = session.step(**inputs(case))['result']
        self.assertEqual(result['status'], 'STOP')
        self.assertIsNone(result['checkpoint'])
        self.assertEqual(result['events'], [])
        self.assertEqual(result['last_closed_date'], '2020-10-07')
        self.assertTrue(any(c['security_id'] == T and c['source_status'] == 'STOP'
                            and c['action'] == 'STOP' for c in result['conditions']))

    def test_overdue_open_right_blocks_before_processing_and_reports_key(self):
        def make_overdue(doc):
            right, = [r for r in doc['ledger_state']['rights']
                      if r['security_id'] == MRK and r['origin'] == '2020-06-02']
            self.assertEqual(right['status'], 'OPEN')
            right['scheduled_date'] = '2020-06-10'
            for signature_field in right['source_signature']:
                if signature_field[0] == 'scheduled_date':
                    signature_field[1] = '2020-06-10'

        args = edit_input(inputs(self.old_right), 'queue', make_overdue)
        ctx = fixtures29._context(ROOT)
        prior = ctx.window.restore_checkpoint(ctx.bundle.catalog, 'H', args['queue'], digest(args['queue']))
        self.assertTrue(prior['queue_complete'])
        self.assertEqual(prior['asof'], '2020-06-11')
        with self.assertRaises(session.SessionStop) as caught:
            session.step(**args)
        error = caught.exception
        self.assertEqual((error.status, error.reason, error.last_closed_date),
                         ('STOP', 'overdue_open_right', '2020-06-11'))
        self.assertEqual({name: error.key[name] for name in ('model', 'signal', 'date', 'security_id',
                                                             'origin', 'scheduled_date')},
                         dict(model='H', signal='2020-05-29', date='2020-06-12', security_id=MRK,
                              origin='2020-06-02', scheduled_date='2020-06-10'))

    def test_day_hash_schema_and_canonical_encoding(self):
        args = inputs(self.june)
        for mutation in (
            lambda a: a.update(day_sha256='0' * 64),
            lambda a: a.update(day_sha256=digest(a['day']).upper()),
            lambda a: a.update(day=a['day'] + b' '),
        ):
            altered = copy.deepcopy(args)
            mutation(altered)
            with self.subTest(altered=altered['day_sha256']):
                self.assert_rejected(altered)
        noncanonical = copy.deepcopy(args)
        noncanonical['day'] += b' '
        noncanonical['day_sha256'] = digest(noncanonical['day'])
        self.assert_rejected(noncanonical)
        for edit in (lambda d: d.pop('account_sha256'),
                     lambda d: d.update(unexpected='field'),
                     lambda d: d.update(account_sha256='not-an-independent-hash'),
                     lambda d: d.update(date='2020-06-13'),
                     lambda d: d.update(previous_date='2020-06-10')):
            with self.subTest(edit=edit):
                self.assert_rejected(edit_document(args, edit))

    def test_queue_positions_and_phase_hashes_are_not_self_attested(self):
        for name in ('queue', 'positions', 'phase'):
            with self.subTest(name=name):
                args = inputs(self.quiet)
                args[name] += b' '
                self.assert_rejected(args)

    def test_last_closed_date_survives_invalid_positions_or_phase_only(self):
        for name in ('positions', 'phase'):
            with self.subTest(name=name):
                args = inputs(self.quiet)
                args[name] += b' '
                with self.assertRaises(session.SessionStop) as caught:
                    session.step(**args)
                self.assertEqual(caught.exception.reason, name + '_sha256_mismatch')
                self.assertEqual(caught.exception.last_closed_date, '2020-01-02')
                self.assertEqual(caught.exception.key['date'], '2020-01-03')
        args = edit_document(inputs(self.quiet), lambda d: d.update(phase_sha256='INVALID'))
        with self.assertRaises(session.SessionStop) as caught:
            session.step(**args)
        self.assertEqual(caught.exception.last_closed_date, '2020-01-02')
        args = inputs(self.quiet)
        args['queue'] += b' '
        with self.assertRaises(session.SessionStop) as caught:
            session.step(**args)
        self.assertEqual(caught.exception.reason, 'queue_sha256_mismatch')
        self.assertEqual(caught.exception.last_closed_date, 'UNKNOWN')

    def test_validly_repinned_inputs_still_require_full_inventory_and_phase(self):
        args = inputs(self.quiet)
        self.assertEqual(self.quiet['result']['events'], [])
        for name, edit in (
            ('positions', lambda d: d.update(complete=False)),
            ('positions', lambda d: d['positions'].pop(next(iter(d['positions'])))),
            ('positions', lambda d: d['positions'][next(iter(d['positions']))].update(quantity=None)),
            ('positions', lambda d: d.update(date='2020-01-02')),
            ('phase', lambda d: d.update(complete=False)),
            ('phase', lambda d: d.update(scope='ARCHIVE')),
            ('phase', lambda d: d.update(model='B')),
        ):
            with self.subTest(name=name, edit=edit):
                self.assert_rejected(edit_input(args, name, edit))

    def test_wrong_book_path_and_day_slot_are_rejected(self):
        args = inputs(self.june)
        wrong_day = edit_document(args, lambda d: d['slot'].update(path='stressed'))
        self.assert_rejected(wrong_day)
        wrong_slot = copy.deepcopy(args)
        wrong_slot['slot']['path'] = 'stressed'
        self.assert_rejected(wrong_slot)

    def test_repinning_new_quantity_does_not_make_old_proof_valid(self):
        args = inputs(self.june)
        changed = edit_input(args, 'positions', lambda d: d['positions'][VRSK].update(quantity=7))
        # Документ дня привязан к q=7, но внешний пакет доказательств - к q=3
        self.assert_no_snapshot(changed)

    def test_untrusted_or_changed_proof_and_missing_proof_cannot_release_snapshot(self):
        args = inputs(self.june)
        changed = change_proof(args, lambda p: p.update(session='2020-06-11'), pin=False)
        self.assert_no_snapshot(changed)
        changed = change_proof(args, lambda p: p.update(session='2020-06-11'))
        self.assert_no_snapshot(changed)
        changed = copy.deepcopy(args)
        changed['proof_sha256'] = None
        self.assert_no_snapshot(changed)
        changed = copy.deepcopy(args)
        changed['proof'] = None
        self.assert_no_snapshot(changed)


if __name__ == '__main__':
    unittest.main()
