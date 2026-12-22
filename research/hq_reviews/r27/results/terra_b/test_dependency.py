#!/usr/bin/env python3
"""Изолированные проверки нулевой зависимости и сохранения прав"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dependency
import fixtures
import window


ROOT = Path(__file__).resolve().parents[5]
CAT = window.Catalog(ROOT)
DTE = 'CUSIP.233331107'
PFE = 'CUSIP.717081103'


def positions(model, scope, by_date):
    return fixtures.positions(model, scope, by_date, catalog=CAT)


def pfe_proof(*args, **kwargs):
    return fixtures.pfe_proof(*args, catalog=CAT, **kwargs)


def cash(catalog, model, signal, session, sid, cp, pin, proof, proof_pin, provider):
    dates = json.loads(proof)['possible_dates']
    return dependency.cash_dependency(catalog, model, signal, session, sid, cp, pin, proof, proof_pin,
                                      provider, fixtures.anchors(provider, dates))


def process(catalog, model, signal, end, cp, pin, pos, phase, **options):
    asof = json.loads(cp)['asof']
    days = [d for d in catalog.sessions[signal] if asof < d <= end]
    return window.process_window(catalog, model, signal, end, cp, pin, pos, phase,
                                 position_pins={}, phase_pins=fixtures.anchors(phase, days), **options)


class DependencyTests(unittest.TestCase):
    def test_cash_zero_needs_full_proofs_and_nonzero_stops(self):
        cp, pin = fixtures.empty_before(CAT, 'H', '2020-02-28', '2020-03-13')
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-02-28', '2020-03-13', DTE, ['2020-03-13'])
        provider = positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: 0}})
        result = cash(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin, provider)
        self.assertEqual((result['decision'], result['source_status'], result['old_open']), ('NO_NEW_RIGHT_CONDITIONAL', 'STOP', 0))
        for field in ('basis_complete', 'cash_only', 'links_complete'):
            changed = json.loads(proof)
            changed[field] = False
            altered = window.encode(changed)
            with self.assertRaises(window.Stop):
                cash(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, altered, window.sha(altered), provider)
        changed = json.loads(proof)
        changed['linked_ids'] = [DTE, 'CHILD']
        altered = window.encode(changed)
        with self.assertRaises(window.Stop):
            cash(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, altered, window.sha(altered), provider)
        for value in (1, None):
            with self.assertRaises(window.Stop):
                cash(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin,
                                           positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: value}}))
        bad = json.loads(cp)
        bad['queue_complete'] = False
        payload = window.encode(bad)
        with self.assertRaises(window.Stop):
            cash(CAT, 'H', '2020-02-28', '2020-03-13', DTE, payload, window.sha(payload), proof, proof_pin, provider)

    def test_t_conflict_needs_both_dates(self):
        sid = 'CUSIP.00206R102'
        cp, pin = fixtures.empty_before(CAT, 'H', '2020-09-30', '2020-10-08')
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-09-30', '2020-10-08', sid, ['2020-10-08'])
        provider = positions('H', 'SYNTHETIC', {'2020-10-08': {sid: 0}, '2020-10-09': {sid: 0}})
        with self.assertRaises(window.Stop):
            cash(CAT, 'H', '2020-09-30', '2020-10-08', sid, cp, pin, proof, proof_pin, provider)
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-09-30', '2020-10-08', sid, ['2020-10-08', '2020-10-09'])
        result = cash(CAT, 'H', '2020-09-30', '2020-10-08', sid, cp, pin, proof, proof_pin, provider)
        self.assertEqual(result['decision'], 'NO_NEW_RIGHT_CONDITIONAL')
        self.assertEqual(result['date_status'], 'UNKNOWN_CONFLICT')

    def test_self_rehashed_zero_is_not_an_independent_position_pin(self):
        cp, pin = fixtures.empty_before(CAT, 'H', '2020-02-28', '2020-03-13')
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-02-28', '2020-03-13', DTE, ['2020-03-13'])
        trusted = positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: 1}})
        pins = fixtures.anchors(trusted, ['2020-03-13'])
        def altered(session):
            data, _ = trusted(session)
            doc = json.loads(data)
            doc['positions'][DTE]['quantity'] = 0
            data = window.encode(doc)
            return data, window.sha(data)
        with self.assertRaises(window.Stop):
            dependency.cash_dependency(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin,
                                       altered, pins)

    def test_dependency_rejects_stale_queue_even_with_valid_hash(self):
        cp, pin = fixtures.fresh(CAT, 'H', '2020-02-28')
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-02-28', '2020-03-13', DTE, ['2020-03-13'])
        provider = positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: 0}})
        with self.assertRaisesRegex(window.Stop, 'queue_not_at_previous_session'):
            cash(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin, provider)
        first_cp, first_pin = fixtures.empty_before(CAT, 'H', '2020-02-28', '2020-03-02')
        first, _ = dependency._queue(CAT, 'H', '2020-02-28', first_cp, first_pin, '2020-03-02')
        self.assertEqual(first['asof'], '2020-02-28')

    def test_missing_position_provider_returns_keyed_stop(self):
        cp, pin = fixtures.empty_before(CAT, 'H', '2020-02-28', '2020-03-13')
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-02-28', '2020-03-13', DTE, ['2020-03-13'])
        def missing_file(_):
            raise FileNotFoundError('missing inventory')
        for provider in ({}.__getitem__, missing_file):
            with self.assertRaises(window.Stop) as caught:
                dependency.cash_dependency(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin,
                                           proof, proof_pin, provider, {})
            self.assertEqual(caught.exception.reason, 'position_provider_unavailable')
            self.assertEqual(caught.exception.key['date'], '2020-03-13')
            self.assertEqual(caught.exception.key['security_id'], DTE)

    def test_old_positive_right_is_preserved_and_paid_after_phase(self):
        old = fixtures.synthetic_right(CAT, '2020-02-28', '2020-03-02', '2020-03-12', DTE, '0.5', '2020-03-13', 1)
        cp, pin = old['checkpoint'], window.sha(old['checkpoint'])
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-02-28', '2020-03-13', DTE, ['2020-03-13'])
        result = cash(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin,
                                            positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: 0}}))
        self.assertEqual((result['old_positive'], result['payments_due'], result['checkpoint_sha256']), (1, 1, pin))
        follow = process(CAT, 'H', '2020-02-28', '2020-03-13', cp, pin,
                                       positions('H', 'SYNTHETIC', {}), fixtures.phase('H', 'SYNTHETIC'), synthetic_rows=[])
        self.assertEqual(follow['status'], 'CONDITIONAL')
        self.assertEqual([(r['type'], r['origin'], r['amount_usd']) for r in follow['events']], [('dividend_payment', '2020-03-02', '0.5')])

    def test_pfe_zero_audit_requires_all_dimensions(self):
        original = fixtures.synthetic_right(CAT, '2020-10-30', '2020-11-05', '2020-11-16', PFE, '0.38', '2020-12-01', 0)
        cp, cp_sha = original['checkpoint'], window.sha(original['checkpoint'])
        pos, pos_sha = positions('H', 'SYNTHETIC', {'2020-11-17': {PFE: 0}})('2020-11-17')
        links, claims = {PFE: 'RELATED'}, {f'H|{PFE}|2020-11-05': 'FIXED_CASH_ONLY'}
        proof, proof_sha = pfe_proof('H', '2020-11-17', cp_sha, pos_sha, links, claims)
        got = dependency.pfe_dependency(CAT, 'H', '2020-11-17', cp, cp_sha, pos, pos_sha, proof, proof_sha)
        self.assertEqual((got['decision'], got['related_zero_cash'], got['checkpoint_sha256']), ('MODEL_ZERO_CASH_ONLY_CONDITIONAL', 1, cp_sha))
        for change in ({'links_complete': False}, {'basis_complete': False}, {'rights_complete': False},
                       {'noncash_absent': False}, {'links': {PFE: 'UNKNOWN'}}, {'claims': {}},
                       {'claims': {f'H|{PFE}|2020-11-05': 'NONCASH'}}):
            proof, proof_sha = pfe_proof('H', '2020-11-17', cp_sha, pos_sha, links, claims, **change)
            with self.assertRaises(window.Stop):
                dependency.pfe_dependency(CAT, 'H', '2020-11-17', cp, cp_sha, pos, pos_sha, proof, proof_sha)
        for value in (None, 1):
            pos, pos_sha = positions('H', 'SYNTHETIC', {'2020-11-17': {PFE: value}})('2020-11-17')
            proof, proof_sha = pfe_proof('H', '2020-11-17', cp_sha, pos_sha, links, claims)
            with self.assertRaises(window.Stop):
                dependency.pfe_dependency(CAT, 'H', '2020-11-17', cp, cp_sha, pos, pos_sha, proof, proof_sha)
        pos, pos_sha = positions('H', 'SYNTHETIC', {'2020-11-17': {PFE: 0, 'CHILD': 1}})('2020-11-17')
        proof, proof_sha = pfe_proof('H', '2020-11-17', cp_sha, pos_sha, {PFE: 'RELATED', 'CHILD': 'RELATED'}, claims)
        with self.assertRaises(window.Stop):
            dependency.pfe_dependency(CAT, 'H', '2020-11-17', cp, cp_sha, pos, pos_sha, proof, proof_sha)

    def test_pfe_positive_old_right_blocks(self):
        original = fixtures.synthetic_right(CAT, '2020-10-30', '2020-11-05', '2020-11-16', PFE, '0.38', '2020-12-01', 1)
        cp, cp_sha = original['checkpoint'], window.sha(original['checkpoint'])
        pos, pos_sha = positions('H', 'SYNTHETIC', {'2020-11-17': {PFE: 0}})('2020-11-17')
        claims = {f'H|{PFE}|2020-11-05': 'FIXED_CASH_ONLY'}
        proof, proof_sha = pfe_proof('H', '2020-11-17', cp_sha, pos_sha, {PFE: 'RELATED'}, claims)
        with self.assertRaises(window.Stop):
            dependency.pfe_dependency(CAT, 'H', '2020-11-17', cp, cp_sha, pos, pos_sha, proof, proof_sha)

    def test_pfe_rejects_stale_but_complete_rehashed_queue(self):
        original = fixtures.synthetic_right(CAT, '2020-10-30', '2020-11-05', '2020-11-16', PFE, '0.38', '2020-12-01', 0)
        document = json.loads(original['checkpoint'])
        document['asof'] = document['ledger_state']['last_closed_date'] = '2020-11-05'
        cp = window.encode(document)
        cp_sha = window.sha(cp)
        pos, pos_sha = positions('H', 'SYNTHETIC', {'2020-11-17': {PFE: 0}})('2020-11-17')
        claims = {f'H|{PFE}|2020-11-05': 'FIXED_CASH_ONLY'}
        proof, proof_sha = pfe_proof('H', '2020-11-17', cp_sha, pos_sha, {PFE: 'RELATED'}, claims)
        with self.assertRaisesRegex(window.Stop, 'queue_not_at_previous_session'):
            dependency.pfe_dependency(CAT, 'H', '2020-11-17', cp, cp_sha, pos, pos_sha, proof, proof_sha)

    def test_pfe_missing_or_altered_zero_audit_blocks(self):
        original = fixtures.synthetic_right(CAT, '2020-10-30', '2020-11-05', '2020-11-16', PFE, '0.38', '2020-12-01', 0)
        document = json.loads(original['checkpoint'])
        document['ledger_state']['rights'] = []
        missing = window.encode(document)
        altered = fixtures.synthetic_right(CAT, '2020-10-30', '2020-11-05', '2020-11-16', PFE, '0.39', '2020-12-01', 0)['checkpoint']
        pos, pos_sha = positions('H', 'SYNTHETIC', {'2020-11-17': {PFE: 0}})('2020-11-17')
        for cp, claims in ((missing, {}), (altered, {f'H|{PFE}|2020-11-05': 'FIXED_CASH_ONLY'})):
            pin = window.sha(cp)
            proof, proof_sha = pfe_proof('H', '2020-11-17', pin, pos_sha, {PFE: 'RELATED'}, claims)
            with self.assertRaisesRegex(window.Stop, 'missing_or_changed_zero_cash_audit'):
                dependency.pfe_dependency(CAT, 'H', '2020-11-17', cp, pin, pos, pos_sha, proof, proof_sha)


if __name__ == '__main__':
    unittest.main(verbosity=2)
