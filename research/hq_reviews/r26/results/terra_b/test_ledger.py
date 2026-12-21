#!/usr/bin/env python3
"""Границы модуля прав на искусственных входах"""

import json
import sys
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger


def event(origin='2020-01-02', due='2020-01-24', rate='0.615', sid='TEST',
          signal='2019-12-31', end='2020-01-31'):
    return dict(signal=signal, window_end=end, security_id=sid, origin=origin, event_type='dividends',
                per_share_usd=rate, scheduled_date=due, unit='USD_PER_SHARE', admission='SYNTHETIC',
                source_status='SYNTHETIC', basis_failure=False, cash_failure=False,
                source_symbol=sid, v1_security_id='TEST', source_evidence='TEST', source_grade='TEST',
                raw_cash_usd=rate, raw_split_ratio='1.0')


def position(q, lot_ref='LOT-1'):
    return {'quantity': q, 'complete': True, 'evidence_ref': 'SYNTHETIC_PROOF', 'lots': [{'lot_ref': lot_ref, 'quantity': q}]}


class LedgerTests(unittest.TestCase):
    def test_explicit_completeness_and_zero(self):
        with self.assertRaises(ledger.Stop):
            ledger.new_state(False, 'SYNTHETIC_EMPTY_RIGHTS')
        with self.assertRaises(ledger.Stop):
            ledger.new_state(True, 'UNKNOWN')
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS')
        with self.assertRaises(ledger.Stop):
            ledger.accrue_before_trades(s, '2020-01-02', ['H'], {}, [event()])
        with self.assertRaises(ledger.Stop):
            ledger.accrue_before_trades(s, '2020-01-02', ['H'], {('H', 'TEST'): {'quantity': 0}}, [event()])
        with self.assertRaises(ledger.Stop):
            ledger.accrue_before_trades(s, '2020-01-02', ['H'], {('H', 'TEST'): {'quantity': 0, 'complete': True}}, [event()])
        s, emitted = ledger.accrue_before_trades(s, '2020-01-02', ['H'], {('H', 'TEST'): position(0)}, [event()])
        self.assertEqual(emitted[0]['amount_usd'], '0')
        self.assertEqual(ledger.open_rights(s)[0]['amount_usd'], '0')

    def test_pretrade_right_survives_sale_and_lot(self):
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS')
        s, emitted = ledger.accrue_before_trades(s, '2020-01-02', ['H'], {('H', 'TEST'): position(128, 'LOT-A')}, [event()])
        self.assertEqual(emitted[0]['amount_usd'], '78.72')
        self.assertEqual(s['rights'][0]['lots'], [{'lot_ref': 'LOT-A', 'quantity': 128, 'amount_usd': '78.72'}])
        with self.assertRaises(ledger.Stop):
            ledger.pay_after_trades(s, '2020-01-02', False)
        s, paid = ledger.pay_after_trades(s, '2020-01-02', True)
        self.assertFalse(paid)
        s = json.loads(json.dumps(s))
        s, _ = ledger.accrue_before_trades(s, '2020-01-24', ['H'], {}, [])
        s, paid = ledger.pay_after_trades(s, '2020-01-24', True)
        self.assertEqual(paid[0]['amount_usd'], '78.72')
        self.assertEqual(s['rights'][0]['lots'][0]['lot_ref'], 'LOT-A')
        self.assertEqual(s['rights'][0]['status'], 'PAID_CONDITIONAL')
        self.assertEqual(ledger.open_rights(s), [])
        with self.assertRaises(ledger.Stop):
            ledger.pay_after_trades(s, '2020-01-24', True)

    def test_zero_payment_and_unknown_lot_are_preserved(self):
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS')
        s, _ = ledger.accrue_before_trades(s, '2020-01-02', ['B'], {('B', 'TEST'): {'quantity': 0, 'complete': True, 'evidence_ref': 'SYNTHETIC'}}, [event()])
        self.assertEqual(s['rights'][0]['lots'][0]['lot_ref'], 'UNKNOWN')
        s, _ = ledger.pay_after_trades(s, '2020-01-02', True)
        s, _ = ledger.accrue_before_trades(s, '2020-01-24', ['B'], {}, [])
        s, paid = ledger.pay_after_trades(s, '2020-01-24', True)
        self.assertEqual(paid[0]['amount_usd'], '0')

    def test_overlapping_snapshots_and_conflicts(self):
        early = event('2020-07-01', '2020-07-24', '0.45', signal='2020-05-29', end='2020-06-30')
        current = event('2020-07-01', '2020-07-24', '0.45', signal='2020-06-30', end='2020-07-31')
        pos = {('H', 'TEST'): position(1)}
        s, emitted = ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS'), '2020-07-01', ['H'], pos, [early, current])
        self.assertEqual(len(emitted), 1)
        self.assertEqual(len(s['rights']), 1)
        conflict = dict(early, scheduled_date='2020-07-27')
        for records in ([early, conflict], [conflict, current], [early]):
            with self.assertRaises(ledger.Stop):
                ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS'), '2020-07-01', ['H'], pos, records)

    def test_unknown_candidate_and_invalid_lots_stop(self):
        pos = {('H', 'TEST'): position(0)}
        bad = dict(event(), admission='SOURCE_CONDITIONAL', source_status='unresolved_cash_amount_or_payment', cash_failure=True)
        initial = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS')
        original = json.dumps(initial, sort_keys=True)
        with self.assertRaises(ledger.Stop):
            ledger.accrue_before_trades(initial, '2020-01-02', ['H'], pos, [bad])
        self.assertEqual(json.dumps(initial, sort_keys=True), original)
        with self.assertRaises(ledger.Stop):
            ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS'), '2020-01-02', ['H'],
                                       {('H', 'TEST'): {'quantity': 2, 'complete': True, 'evidence_ref': 'SYNTHETIC',
                                                        'lots': [{'lot_ref': 'A', 'quantity': 1}]}}, [event()])
        with self.assertRaises(ledger.Stop):
            ledger.money(0.52)

    def test_tampered_checkpoint_is_blocked(self):
        state, _ = ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS'), '2020-01-02', ['H'],
                                               {('H', 'TEST'): position(1)}, [event()])
        state, _ = ledger.pay_after_trades(state, '2020-01-02', True)
        changed = json.loads(json.dumps(state))
        changed['rights'][0]['cash_available'] = '0'
        with self.assertRaises(ledger.Stop):
            ledger.open_rights(changed)
        changed = json.loads(json.dumps(state))
        changed['rights'].append(changed['rights'][0].copy())
        with self.assertRaises(ledger.Stop):
            ledger.open_rights(changed)

    def test_missed_due_date_never_moves_automatically(self):
        s, _ = ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS'), '2020-01-02', ['H'],
                                           {('H', 'TEST'): position(1)}, [event(due='2020-01-05')])
        s, _ = ledger.pay_after_trades(s, '2020-01-02', True)
        before = json.dumps(s, sort_keys=True)
        with self.assertRaises(ledger.Stop):
            ledger.accrue_before_trades(s, '2020-01-06', ['H'], {}, [])
        self.assertEqual(json.dumps(s, sort_keys=True), before)

    def test_year_end_right_stays_open(self):
        e = event('2020-12-30', '2021-01-14', '0.315', signal='2020-11-30', end='2020-12-30')
        s, _ = ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS'), '2020-12-30', ['H'], {('H', 'TEST'): position(2)}, [e])
        s, paid = ledger.pay_after_trades(s, '2020-12-30', True)
        self.assertFalse(paid)
        self.assertEqual(ledger.open_rights(s)[0]['scheduled_date'], '2021-01-14')
        with self.assertRaises(ledger.Stop):
            ledger.accrue_before_trades(s, '2021-01-04', ['H'], {}, [])

    def test_exact_decimal_without_cent_rounding(self):
        rate = '0.123456789012345678901234567890123456789'
        s, emitted = ledger.accrue_before_trades(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS'), '2020-01-02', ['H'],
                                                  {('H', 'TEST'): position(101)}, [event(rate=rate)])
        self.assertEqual(Fraction(Decimal(emitted[0]['amount_usd'])), Fraction(Decimal(rate)) * 101)
        self.assertEqual(len(s['rights']), 1)

    def test_pfe_gate_requires_zero_positions_and_all_rights(self):
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS')
        pos = {('H', 'PFE'): position(0)}
        self.assertEqual(ledger.gate_ambiguous_basis(s, 'H', 'PFE', pos, ['PFE'], True, True, 'SYNTHETIC_RELATION'), 'SKIP_CONDITIONAL_ON_PROOF')
        for bad, complete in (({}, True), ({('H', 'PFE'): position(1)}, True), (pos, False)):
            with self.assertRaises(ledger.Stop):
                ledger.gate_ambiguous_basis(s, 'H', 'PFE', bad, ['PFE'], complete, True, 'SYNTHETIC_RELATION')
        with self.assertRaises(ledger.Stop):
            ledger.gate_ambiguous_basis(s, 'H', 'PFE', {**pos, ('H', 'CHILD'): position(1)}, ['PFE', 'CHILD'], True, True, 'SYNTHETIC_RELATION')
        s, _ = ledger.accrue_before_trades(s, '2020-01-02', ['H'], pos, [event(sid='PFE')])
        s, _ = ledger.pay_after_trades(s, '2020-01-02', True)
        with self.assertRaises(ledger.Stop):
            ledger.gate_ambiguous_basis(s, 'H', 'PFE', pos, ['PFE'], True, True, 'SYNTHETIC_RELATION')
        with self.assertRaises(ledger.Stop):
            ledger.gate_ambiguous_basis(ledger.new_state(True, 'SYNTHETIC'), 'H', 'PFE', pos, ['PFE'], True, True, 'UNKNOWN')


if __name__ == '__main__':
    unittest.main(verbosity=2)
