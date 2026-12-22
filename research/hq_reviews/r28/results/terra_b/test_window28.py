"""Проверки одного окна R28 на отдельно закрепленных искусственных входах"""

import base64
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r28_terra_b as r28


ROOT = Path(__file__).resolve().parents[5]
DTE = 'CUSIP.233331107'
MRK = 'CUSIP.58933Y105'
T = 'CUSIP.00206R102'
PFE = 'CUSIP.717081103'
VRSK = 'CUSIP.92345Y106'


class Window28Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = r28.Bundle(ROOT)
        cls.cat = cls.bundle.catalog
        cls.w = cls.bundle.window
        cls.f = cls.bundle.fixtures

    def test_pinned_modules_are_isolated_from_other_role_imports(self):
        others = {name: types.ModuleType('other_role_' + name) for name in ('window', 'dependency', 'fixtures')}
        original_path = sys.path[:]
        with patch.dict(sys.modules, others):
            bundle = r28.Bundle(ROOT)
            helper = bundle.archive_helpers()
            self.assertIs(bundle.dependency.window, bundle.window)
            self.assertIs(bundle.fixtures.window, bundle.window)
            self.assertIs(helper.window, bundle.window)
            self.assertIs(helper.dependency, bundle.dependency)
            for name in others:
                self.assertIs(sys.modules[name], others[name])
            self.assertEqual(sys.path, original_path)

    def test_source_rows_and_terms_cannot_be_changed_after_pinning(self):
        for field in ('events', 'terms'):
            with self.subTest(field=field):
                bundle = r28.Bundle(ROOT)
                cat, f, w = bundle.catalog, bundle.fixtures, bundle.window
                cp, pin = f.empty_before(cat, 'H', '2020-02-28', '2020-03-13')
                rows = [dict(row) for row in getattr(cat, field)]
                rows[0]['security_id'] = 'SYNTHETIC_TAMPER'
                setattr(cat, field, tuple(rows))
                with self.assertRaisesRegex(w.Stop, 'live_catalog_modified'):
                    r28.process_window(bundle, 'H', '2020-02-28', '2020-03-13', cp, pin,
                                       lambda _: None, lambda _: None, position_pins={}, phase_pins={},
                                       accept_fixed_tape=True)

    def test_provider_cannot_change_pinned_catalog_during_day(self):
        for field in ('positions_provider', 'phase_provider'):
            with self.subTest(provider=field):
                args = self.prepare()
                original = args[field]
                original_events = self.cat.events
                def tamper(day):
                    result = original(day)
                    self.cat.events = original_events[1:]
                    return result
                args[field] = tamper
                try:
                    result = self.run_window(args)
                finally:
                    self.cat.events = original_events
                self.assert_stopped(result, '2020-03-13')
                self.assertEqual(result['events'], [])

    def test_provider_cannot_replace_independent_position_or_phase_pins(self):
        args = self.prepare(quantities={'2020-03-13': {DTE: 1}})
        zero = self.f.positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: 0}}, catalog=self.cat)
        pins = args['position_pins']
        def replace_position(day):
            payload, sha = zero(day)
            pins[day] = sha
            return payload, sha
        args['positions_provider'] = replace_position
        self.assert_stopped(self.run_window(args), '2020-03-13')

        args = self.prepare()
        original_phase, pins = args['phase_provider'], args['phase_pins']
        def replace_phase(day):
            payload, _ = original_phase(day)
            doc = json.loads(payload)
            doc['evidence_ref'] = 'SYNTHETIC_DIFFERENT_PHASE'
            payload = self.w.encode(doc)
            pins[day] = self.w.sha(payload)
            return payload, self.w.sha(payload)
        args['phase_provider'] = replace_phase
        result = self.run_window(args)
        self.assert_stopped(result, '2020-03-13')
        self.assertEqual(result['events'], [])

    def test_provider_cannot_add_future_proof_during_prior_day(self):
        signal, day, prior = '2020-02-28', '2020-03-13', '2020-03-12'
        cp, pin = self.f.empty_before(self.cat, 'H', signal, prior)
        pos = self.f.positions('H', 'SYNTHETIC', {}, catalog=self.cat)
        phase = self.f.phase('H', 'SYNTHETIC')
        position_pins = self.f.anchors(pos, [prior, day])
        phase_pins = self.f.anchors(phase, [prior, day])
        prefix = r28.process_window(self.bundle, 'H', signal, prior, cp, pin, pos, phase,
                                    position_pins=position_pins, phase_pins=phase_pins, accept_fixed_tape=True)
        self.assertEqual(prefix['status'], 'CONDITIONAL')
        raw, _ = self.f.date_proof('H', 'SYNTHETIC', signal, day, DTE, [day])
        key = ('H', signal, day, DTE, 'dividends', day)
        evidence, evidence_sha = r28.make_evidence(self.bundle, key, prefix['checkpoint_sha256'], position_pins, raw)
        proofs, proof_pins = {}, {}
        def add_proof(session):
            if session == prior:
                proofs[key], proof_pins[key] = evidence, evidence_sha
            return phase(session)
        result = r28.process_window(self.bundle, 'H', signal, day, cp, pin, pos, add_proof,
                                    position_pins=position_pins, phase_pins=phase_pins, accept_fixed_tape=True,
                                    enable_synthetic_zero=True, proofs=proofs, proof_pins=proof_pins)
        self.assert_stopped(result, day)
        self.assertEqual(result['conditions'][0]['reason'], 'missing_independent_proof')

    def prepare(self, signal='2020-02-28', day='2020-03-13', model='H', quantities=None,
                dates=None, checkpoint=None):
        cat, f = self.cat, self.f
        cp, cp_sha = checkpoint or f.empty_before(cat, model, signal, day)
        pos = f.positions(model, 'SYNTHETIC', quantities or {}, catalog=cat)
        phase = f.phase(model, 'SYNTHETIC')
        rows = [r for r in cat.source_rows(signal, day) if r['cash_failure'] == 'True']
        inner_proofs, proof_dates = {}, {day}
        for row in rows:
            domain = dates if dates is not None else [day]
            proof_dates.update(domain)
            proof, _ = f.date_proof(model, 'SYNTHETIC', signal, day, row['security_id'], domain)
            key = r28.event_key(model, row)
            inner_proofs[key] = proof
        position_pins = f.anchors(pos, sorted(proof_dates))
        bound = {key: r28.make_evidence(self.bundle, key, cp_sha, position_pins, proof)
                 for key, proof in inner_proofs.items()}
        proofs = {key: pair[0] for key, pair in bound.items()}
        proof_pins = {key: pair[1] for key, pair in bound.items()}
        return dict(model=model, signal=signal, end=day, checkpoint_payload=cp, checkpoint_sha=cp_sha,
                    positions_provider=pos, phase_provider=phase, position_pins=position_pins,
                    phase_pins=f.anchors(phase, [day]), accept_fixed_tape=True, enable_synthetic_zero=True,
                    proofs=proofs, proof_pins=proof_pins)

    def run_window(self, args):
        return r28.process_window(self.bundle, **args)

    def rebind_proofs(self, args, position_pins):
        pairs = {}
        for key, wrapped in args['proofs'].items():
            inner = base64.b64decode(json.loads(wrapped)['r27_proof_b64'])
            pairs[key] = r28.make_evidence(self.bundle, key, args['checkpoint_sha'], position_pins, inner)
        return ({key: value[0] for key, value in pairs.items()},
                {key: value[1] for key, value in pairs.items()})

    def assert_stopped(self, result, date):
        self.assertEqual(result['status'], 'STOP')
        self.assertEqual(result['stop']['date'], date)
        self.assertIsNone(result['checkpoint'])
        self.assertIsNone(result['checkpoint_sha256'])
        self.assertEqual(result['actual_cash_available'], 'UNKNOWN')

    def test_default_stop_precedes_position_and_preserves_full_keys(self):
        args = self.prepare('2020-05-29', '2020-06-12')
        def must_not_read(_):
            self.fail('источник остановлен до чтения позиции и фазы')
        args.update(positions_provider=must_not_read, phase_provider=must_not_read,
                    position_pins={}, phase_pins={}, enable_synthetic_zero=False)
        result = self.run_window(args)
        self.assert_stopped(result, '2020-06-12')
        self.assertEqual(result['last_closed_date'], '2020-06-11')
        self.assertEqual(result['events'], [])
        keys = {(r['model'], r['signal'], r['date'], r['security_id'], r['event_type'], r['origin'])
                for r in result['conditions']}
        self.assertEqual(keys, {('H', '2020-05-29', '2020-06-12', sid, 'dividends', '2020-06-12')
                                for sid in (DTE, MRK)})
        self.assertTrue(all(r['source_status'] == 'STOP' and r['action'] == 'STOP' for r in result['conditions']))
        self.assertEqual(result['stop']['security_id'], '')
        self.assertEqual({key['security_id'] for key in result['stop']['blocking_keys']}, {DTE, MRK})

    def test_all_14_original_flags_on_separate_artificial_states(self):
        etr = 'CUSIP.29364G103'
        expected = [
            ('2020-02-28', '2020-03-13', DTE, 'dividends'),
            ('2020-03-31', '2020-04-08', T, 'dividends'),
            ('2020-04-30', '2020-05-06', etr, 'dividends'),
            ('2020-05-29', '2020-06-12', DTE, 'dividends'),
            ('2020-05-29', '2020-06-12', MRK, 'dividends'),
            ('2020-06-30', '2020-07-09', T, 'dividends'),
            ('2020-07-31', '2020-08-12', etr, 'dividends'),
            ('2020-08-31', '2020-09-14', MRK, 'dividends'),
            ('2020-08-31', '2020-09-18', DTE, 'dividends'),
            ('2020-09-30', '2020-10-08', T, 'dividends'),
            ('2020-10-30', '2020-11-10', etr, 'dividends'),
            ('2020-10-30', '2020-11-17', PFE, 'splits'),
            ('2020-11-30', '2020-12-14', MRK, 'dividends'),
            ('2020-11-30', '2020-12-18', DTE, 'dividends'),
        ]
        self.assertEqual(len({signal for signal, _, _, _ in expected}), 10)
        observed = set()
        for signal, day in sorted({(signal, day) for signal, day, _, _ in expected}):
            with self.subTest(signal=signal, date=day):
                args = self.prepare(signal, day)
                args['enable_synthetic_zero'] = False
                result = self.run_window(args)
                self.assert_stopped(result, day)
                for rec in result['conditions']:
                    self.assertEqual((rec['model'], rec['origin'], rec['source_status'], rec['action']),
                                     ('H', day, 'STOP', 'STOP'))
                    observed.add((rec['signal'], rec['date'], rec['security_id'], rec['event_type']))
        self.assertEqual(observed, set(expected))

    def test_synthetic_zero_needs_explicit_enable_and_independent_pins(self):
        args = self.prepare()
        result = self.run_window(args)
        self.assertEqual(result['status'], 'CONDITIONAL')
        self.assertEqual(result['last_closed_date'], '2020-03-13')
        self.assertEqual(result['actual_cash_available'], 'UNKNOWN')
        record, = result['conditions']
        self.assertEqual((record['source_status'], record['assessment'], record['action']),
                         ('STOP', 'NO_NEW_RIGHT_CONDITIONAL', 'SKIP_NEW_ACCRUAL_CONDITIONAL'))
        self.assertEqual(result['events'], [])
        self.assertEqual(json.loads(result['checkpoint'])['asof'], '2020-03-13')
        for missing in ('proofs', 'proof_pins', 'position_pins', 'phase_pins'):
            with self.subTest(missing=missing):
                bad = dict(args, **{missing: {}})
                self.assert_stopped(self.run_window(bad), '2020-03-13')
        disabled = dict(args, enable_synthetic_zero=False)
        self.assert_stopped(self.run_window(disabled), '2020-03-13')
        with self.assertRaises(self.w.Stop):
            self.run_window(dict(args, accept_fixed_tape=False))

    def test_positive_unknown_and_incomplete_proofs_stop(self):
        for quantity in (1, None):
            with self.subTest(quantity=quantity):
                args = self.prepare(quantities={'2020-03-13': {DTE: quantity}})
                self.assert_stopped(self.run_window(args), '2020-03-13')
        for field, value in (('complete', False), ('basis_complete', False), ('cash_only', False),
                             ('links_complete', False), ('linked_ids', [DTE, 'CHILD']),
                             ('model', 'B'), ('date', '2020-03-12'), ('security_id', MRK),
                             ('scope', 'EXTERNAL')):
            with self.subTest(field=field):
                args = self.prepare()
                key, = args['proofs']
                envelope = json.loads(args['proofs'][key])
                doc = json.loads(base64.b64decode(envelope['r27_proof_b64']))
                doc[field] = value
                payload = self.w.encode(doc)
                wrapped, sha = r28.make_evidence(self.bundle, key, args['checkpoint_sha'], args['position_pins'], payload)
                args['proofs'] = {key: wrapped}
                args['proof_pins'] = {key: sha}
                self.assert_stopped(self.run_window(args), '2020-03-13')

    def test_changed_proof_and_self_rehashed_position_do_not_replace_pins(self):
        args = self.prepare()
        key, = args['proofs']
        changed = json.loads(args['proofs'][key])
        changed['evidence_ref'] = 'SYNTHETIC_DIFFERENT_EVIDENCE'
        args['proofs'] = {key: self.w.encode(changed)}
        self.assert_stopped(self.run_window(args), '2020-03-13')

        args = self.prepare(quantities={'2020-03-13': {DTE: 1}})
        original = args['positions_provider']
        def substitute(date):
            payload, _ = original(date)
            doc = json.loads(payload)
            doc['positions'][DTE]['quantity'] = 0
            altered = self.w.encode(doc)
            return altered, self.w.sha(altered)
        args['positions_provider'] = substitute
        self.assert_stopped(self.run_window(args), '2020-03-13')

    def test_evidence_binds_full_key_queue_and_position_inventory(self):
        args = self.prepare()
        key, = args['proofs']
        for index, value in enumerate(('B', '2020-03-31', '2020-03-16', MRK, 'splits', '2020-03-12')):
            with self.subTest(key_component=index):
                doc = json.loads(args['proofs'][key])
                doc['key'][index] = value
                changed = self.w.encode(doc)
                bad = dict(args, proofs={key: changed}, proof_pins={key: self.w.sha(changed)})
                self.assert_stopped(self.run_window(bad), '2020-03-13')
        for field, value in (('scope', 'EXTERNAL'), ('checkpoint_sha256', '0' * 64),
                             ('position_sha256', {'2020-03-13': '0' * 64})):
            with self.subTest(field=field):
                doc = json.loads(args['proofs'][key])
                doc[field] = value
                changed = self.w.encode(doc)
                bad = dict(args, proofs={key: changed}, proof_pins={key: self.w.sha(changed)})
                self.assert_stopped(self.run_window(bad), '2020-03-13')
        cp = json.loads(args['checkpoint_payload'])
        cp['evidence_ref'] = 'SYNTHETIC_OTHER_COMPLETE_QUEUE'
        changed_cp = self.w.encode(cp)
        self.assert_stopped(self.run_window(dict(args, checkpoint_payload=changed_cp,
                                                  checkpoint_sha=self.w.sha(changed_cp))), '2020-03-13')

        original = args['positions_provider']
        def changed_inventory(date):
            payload, _ = original(date)
            doc = json.loads(payload)
            doc['evidence_ref'] = 'SYNTHETIC_OTHER_COMPLETE_INVENTORY'
            changed = self.w.encode(doc)
            return changed, self.w.sha(changed)
        bad = dict(args, positions_provider=changed_inventory,
                   position_pins={'2020-03-13': changed_inventory('2020-03-13')[1]})
        self.assert_stopped(self.run_window(bad), '2020-03-13')

    def test_simultaneous_flags_share_previous_state_and_day_is_atomic(self):
        args = self.prepare('2020-05-29', '2020-06-12')
        result = self.run_window(args)
        self.assertEqual(result['status'], 'CONDITIONAL')
        self.assertEqual({r['security_id'] for r in result['conditions']}, {DTE, MRK})
        self.assertEqual({r['asof'] for r in result['conditions']}, {'2020-06-11'})
        self.assertEqual({r['queue_sha256'] for r in result['conditions']}, {args['checkpoint_sha']})
        self.assertTrue(all(r['source_status'] == 'STOP' and r['action'] == 'SKIP_NEW_ACCRUAL_CONDITIONAL'
                            for r in result['conditions']))
        self.assertEqual([(r['security_id'], r['type'], r['amount_usd']) for r in result['events']],
                         [(VRSK, 'dividend_entitlement', '0')])

        args = self.prepare('2020-05-29', '2020-06-12', quantities={'2020-06-12': {MRK: 1}})
        result = self.run_window(args)
        self.assert_stopped(result, '2020-06-12')
        self.assertEqual(result['events'], [])
        self.assertEqual(result['last_closed_date'], '2020-06-11')
        by_sid = {r['security_id']: r for r in result['conditions']}
        self.assertEqual(set(by_sid), {DTE, MRK})
        self.assertEqual({r['asof'] for r in by_sid.values()}, {'2020-06-11'})
        self.assertEqual({r['queue_sha256'] for r in by_sid.values()}, {args['checkpoint_sha']})
        self.assertEqual(by_sid[DTE]['action'], 'NOT_APPLIED_DAY_STOP')
        self.assertEqual(by_sid[MRK]['action'], 'STOP')
        self.assertEqual(result['stop']['security_id'], MRK)
        self.assertEqual([key['security_id'] for key in result['stop']['blocking_keys']], [MRK])

    def test_old_positive_and_zero_rights_survive_skip_and_pay_after_phase(self):
        for quantity in (0, 1):
            for due in ('2020-03-13', '2020-03-16'):
                with self.subTest(quantity=quantity, due=due):
                    old = self.f.synthetic_right(self.cat, '2020-02-28', '2020-03-02', '2020-03-12',
                                                 DTE, '0.5', due, quantity)
                    cp = old['checkpoint']
                    before, = json.loads(cp)['ledger_state']['rights']
                    args = self.prepare(checkpoint=(cp, self.w.sha(cp)))
                    result = self.run_window(args)
                    self.assertEqual(result['status'], 'CONDITIONAL')
                    right, = json.loads(result['checkpoint'])['ledger_state']['rights']
                    for field in ('model', 'security_id', 'origin', 'per_share_usd', 'amount_usd',
                                  'quantity_before', 'scheduled_date', 'source_signature', 'cash_available'):
                        self.assertEqual(right[field], before[field])
                    self.assertEqual(right['cash_available'], 'UNKNOWN')
                    if due == '2020-03-13':
                        self.assertEqual((right['status'], right['paid_date']), ('PAID_CONDITIONAL', due))
                        self.assertEqual([(r['type'], r['origin'], r['amount_usd']) for r in result['events']],
                                         [('dividend_payment', '2020-03-02', str(quantity * 0.5).rstrip('0').rstrip('.'))])
                        self.assertEqual(result['event_terms'][0]['planned'], due)
                    else:
                        self.assertEqual(right, before)
                        self.assertEqual(result['events'], [])

    def test_t_requires_zero_on_both_possible_dates(self):
        signal, day = '2020-09-30', '2020-10-08'
        both = [day, '2020-10-09']
        args = self.prepare(signal, day, dates=both)
        result = self.run_window(args)
        self.assertEqual(result['status'], 'CONDITIONAL')
        self.assertEqual(result['conditions'][0]['source_status'], 'STOP')
        self.assertEqual(result['conditions'][0]['assessment'], 'NO_NEW_RIGHT_CONDITIONAL')
        self.assert_stopped(self.run_window(self.prepare(signal, day, dates=[day])), day)
        for changed_day in both:
            with self.subTest(date=changed_day):
                args = self.prepare(signal, day, dates=both, quantities={changed_day: {T: 1}})
                self.assert_stopped(self.run_window(args), day)
        args = self.prepare(signal, day, dates=both)
        del args['position_pins']['2020-10-09']
        self.assert_stopped(self.run_window(args), day)

    def test_mrk_future_schedule_stays_open_without_future_observation(self):
        signal, day = '2020-11-30', '2020-12-14'
        old = self.f.synthetic_right(self.cat, signal, '2020-12-01', '2020-12-11', MRK,
                                     '0.65', '2021-01-08', 1)
        cp = old['checkpoint']
        args = self.prepare(signal, day, checkpoint=(cp, self.w.sha(cp)))
        result = self.run_window(args)
        self.assertEqual(result['status'], 'CONDITIONAL')
        right, = [r for r in json.loads(result['checkpoint'])['ledger_state']['rights'] if r['security_id'] == MRK]
        self.assertEqual((right['origin'], right['scheduled_date'], right['amount_usd'], right['status']),
                         ('2020-12-01', '2021-01-08', '0.65', 'OPEN'))
        self.assertEqual(right['cash_available'], 'UNKNOWN')
        self.assertEqual(result['conditions'][0]['source_status'], 'STOP')

    def test_pfe_zero_cash_audit_does_not_authorize_basis_event(self):
        signal, day = '2020-10-30', '2020-11-17'
        for quantity in (0, 1):
            with self.subTest(quantity=quantity):
                old = self.f.synthetic_right(self.cat, signal, '2020-11-05', '2020-11-16', PFE,
                                             '0.38', '2020-12-01', quantity)
                cp, cp_sha = old['checkpoint'], self.w.sha(old['checkpoint'])
                right, = json.loads(cp)['ledger_state']['rights']
                self.assertEqual((right['status'], right['quantity_before'], right['scheduled_date']),
                                 ('OPEN', quantity, '2020-12-01'))
                args = self.prepare(signal, day, checkpoint=(cp, cp_sha))
                row, = [r for r in self.cat.source_rows(signal, day) if r['security_id'] == PFE]
                key = r28.event_key('H', row)
                proof, pin = self.f.pfe_proof('H', day, cp_sha, args['position_pins'][day],
                                              {PFE: 'RELATED'}, {f'H|{PFE}|2020-11-05': 'FIXED_CASH_ONLY'},
                                              catalog=self.cat)
                proof, pin = r28.make_evidence(self.bundle, key, cp_sha, args['position_pins'], proof)
                args['proofs'], args['proof_pins'] = {key: proof}, {key: pin}
                result = self.run_window(args)
                self.assert_stopped(result, day)
                self.assertEqual(result['events'], [])
                rec, = result['conditions']
                self.assertEqual((rec['security_id'], rec['source_status'], rec['action']), (PFE, 'STOP', 'STOP'))
                self.assertEqual(rec['queue_sha256'], cp_sha)
                if quantity == 0:
                    self.assertEqual(right['amount_usd'], '0')
                    self.assertEqual(rec['assessment'], 'MODEL_ZERO_CASH_ONLY_CONDITIONAL')
                    self.assertEqual(rec['reason'], 'basis_event_not_new_accrual')
                else:
                    self.assertEqual(rec['assessment'], 'NOT_EVALUATED')
                    self.assertIn('dependency_stop', rec['reason'])

    def test_no_exception_for_archive_or_external_scope(self):
        args = self.prepare()
        doc = json.loads(args['checkpoint_payload'])
        for scope in ('ARCHIVE', 'EXTERNAL'):
            with self.subTest(scope=scope):
                changed = dict(doc, scope=scope)
                payload = self.w.encode(changed)
                bad = dict(args, checkpoint_payload=payload, checkpoint_sha=self.w.sha(payload))
                with self.assertRaisesRegex(self.w.Stop, 'synthetic_exception_not_permitted'):
                    self.run_window(bad)

    def test_wrong_book_date_and_provider_failures_stop(self):
        for model in ('H', 'B', 'M'):
            with self.subTest(model=model):
                args = self.prepare(model=model)
                result = self.run_window(args)
                self.assertEqual(result['status'], 'CONDITIONAL')
                self.assertEqual(result['conditions'][0]['model'], model)
        args = self.prepare()
        for name, provider in (
            ('wrong_model', self.f.positions('B', 'SYNTHETIC', {}, catalog=self.cat)),
            ('wrong_date', lambda date: args['positions_provider']('2020-03-12')),
        ):
            with self.subTest(provider=name):
                position_pins = {'2020-03-13': provider('2020-03-13')[1]}
                proofs, proof_pins = self.rebind_proofs(args, position_pins)
                bad = dict(args, positions_provider=provider,
                           position_pins=position_pins, proofs=proofs, proof_pins=proof_pins)
                result = self.run_window(bad)
                self.assert_stopped(result, '2020-03-13')
                self.assertIn('wrong_model_date_scope_or_completeness', result['conditions'][0]['reason'])
        for error in (KeyError('missing'), OSError('unavailable'), ValueError('bad'), RuntimeError('broken')):
            with self.subTest(error=type(error).__name__):
                def unavailable(_):
                    raise error
                self.assert_stopped(self.run_window(dict(args, positions_provider=unavailable)), '2020-03-13')
                self.assert_stopped(self.run_window(dict(args, phase_provider=unavailable)), '2020-03-13')
        for phase in (self.f.phase('B', 'SYNTHETIC'),
                      lambda date: args['phase_provider']('2020-03-12')):
            bad = dict(args, phase_provider=phase, phase_pins={'2020-03-13': phase('2020-03-13')[1]})
            result = self.run_window(bad)
            self.assert_stopped(result, '2020-03-13')
            self.assertEqual(result['conditions'][0]['action'], 'NOT_APPLIED_DAY_STOP')
            self.assertEqual(result['events'], [])
        with self.assertRaises(self.w.Stop):
            self.run_window(dict(args, model='B'))
        with self.assertRaises(self.w.Stop):
            self.run_window(dict(args, end='2020-04-01'))


if __name__ == '__main__':
    unittest.main()
