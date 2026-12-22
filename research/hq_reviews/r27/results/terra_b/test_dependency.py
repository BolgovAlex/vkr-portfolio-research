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


class DependencyTests(unittest.TestCase):
    def test_cash_zero_needs_full_proofs_and_nonzero_stops(self):
        cp, pin = fixtures.fresh(CAT, 'H', '2020-02-28')
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-02-28', '2020-03-13', DTE, ['2020-03-13'])
        provider = positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: 0}})
        result = dependency.cash_dependency(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin, provider)
        self.assertEqual((result['decision'], result['source_status'], result['old_open']), ('NO_NEW_RIGHT_CONDITIONAL', 'STOP', 0))
        for value in (1, None):
            with self.assertRaises(window.Stop):
                dependency.cash_dependency(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin,
                                           positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: value}}))
        bad = json.loads(cp)
        bad['queue_complete'] = False
        payload = window.encode(bad)
        with self.assertRaises(window.Stop):
            dependency.cash_dependency(CAT, 'H', '2020-02-28', '2020-03-13', DTE, payload, window.sha(payload), proof, proof_pin, provider)

    def test_t_conflict_needs_both_dates(self):
        sid = 'CUSIP.00206R102'
        cp, pin = fixtures.fresh(CAT, 'H', '2020-09-30')
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-09-30', '2020-10-08', sid, ['2020-10-08'])
        provider = positions('H', 'SYNTHETIC', {'2020-10-08': {sid: 0}, '2020-10-09': {sid: 0}})
        with self.assertRaises(window.Stop):
            dependency.cash_dependency(CAT, 'H', '2020-09-30', '2020-10-08', sid, cp, pin, proof, proof_pin, provider)
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-09-30', '2020-10-08', sid, ['2020-10-08', '2020-10-09'])
        result = dependency.cash_dependency(CAT, 'H', '2020-09-30', '2020-10-08', sid, cp, pin, proof, proof_pin, provider)
        self.assertEqual(result['decision'], 'NO_NEW_RIGHT_CONDITIONAL')
        self.assertEqual(result['date_status'], 'UNKNOWN_CONFLICT')

    def test_old_positive_right_is_preserved_and_paid_after_phase(self):
        old = fixtures.synthetic_right(CAT, '2020-02-28', '2020-03-02', '2020-03-12', DTE, '0.5', '2020-03-13', 1)
        cp, pin = old['checkpoint'], window.sha(old['checkpoint'])
        proof, proof_pin = fixtures.date_proof('H', 'SYNTHETIC', '2020-02-28', '2020-03-13', DTE, ['2020-03-13'])
        result = dependency.cash_dependency(CAT, 'H', '2020-02-28', '2020-03-13', DTE, cp, pin, proof, proof_pin,
                                            positions('H', 'SYNTHETIC', {'2020-03-13': {DTE: 0}}))
        self.assertEqual((result['old_positive'], result['payments_due'], result['checkpoint_sha256']), (1, 1, pin))
        follow = window.process_window(CAT, 'H', '2020-02-28', '2020-03-13', cp, pin,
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


if __name__ == '__main__':
    unittest.main(verbosity=2)
