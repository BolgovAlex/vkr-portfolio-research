#!/usr/bin/env python3
"""Границы модуля прав на искусственных входах"""

import json
import sys
import tempfile
import unittest
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger


ROOT = Path(__file__).resolve().parents[5]
CAL = ledger.TradingCalendar(ROOT / 'research/s04_next/daily_calendar.csv')


def accrue(state, session, models, positions, events):
    return ledger.accrue_before_trades(state, session, models, positions, events, CAL)


def pay(state, session, complete):
    return ledger.pay_after_trades(state, session, complete, CAL)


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
            ledger.new_state(False, 'SYNTHETIC_EMPTY_RIGHTS', CAL)
        with self.assertRaises(ledger.Stop):
            ledger.new_state(True, 'UNKNOWN', CAL)
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL)
        with self.assertRaises(ledger.Stop):
            accrue(s, '2020-01-02', ['H'], {}, [event()])
        with self.assertRaises(ledger.Stop):
            accrue(s, '2020-01-02', ['H'], {('H', 'TEST'): {'quantity': 0}}, [event()])
        with self.assertRaises(ledger.Stop):
            accrue(s, '2020-01-02', ['H'], {('H', 'TEST'): {'quantity': 0, 'complete': True}}, [event()])
        s, emitted = accrue(s, '2020-01-02', ['H'], {('H', 'TEST'): position(0)}, [event()])
        self.assertEqual(emitted[0]['amount_usd'], '0')
        self.assertEqual(ledger.open_rights(s, CAL)[0]['amount_usd'], '0')

    def test_pretrade_right_survives_sale_and_lot(self):
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL)
        s, emitted = accrue(s, '2020-01-02', ['H'], {('H', 'TEST'): position(128, 'LOT-A')}, [event()])
        self.assertEqual(emitted[0]['amount_usd'], '78.72')
        self.assertEqual(s['rights'][0]['lots'], [{'lot_ref': 'LOT-A', 'quantity': 128, 'amount_usd': '78.72'}])
        with self.assertRaises(ledger.Stop):
            pay(s, '2020-01-02', False)
        s, paid = pay(s, '2020-01-02', True)
        self.assertFalse(paid)
        s = json.loads(json.dumps(s))
        s, _ = accrue(s, '2020-01-24', ['H'], {}, [])
        s, paid = pay(s, '2020-01-24', True)
        self.assertEqual(paid[0]['amount_usd'], '78.72')
        self.assertEqual(s['rights'][0]['lots'][0]['lot_ref'], 'LOT-A')
        self.assertEqual(s['rights'][0]['status'], 'PAID_CONDITIONAL')
        self.assertEqual(ledger.open_rights(s, CAL), [])
        with self.assertRaises(ledger.Stop):
            pay(s, '2020-01-24', True)

    def test_zero_payment_and_unknown_lot_are_preserved(self):
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL)
        s, _ = accrue(s, '2020-01-02', ['B'], {('B', 'TEST'): {'quantity': 0, 'complete': True, 'evidence_ref': 'SYNTHETIC'}}, [event()])
        self.assertEqual(s['rights'][0]['lots'][0]['lot_ref'], 'UNKNOWN')
        s, _ = pay(s, '2020-01-02', True)
        s, _ = accrue(s, '2020-01-24', ['B'], {}, [])
        s, paid = pay(s, '2020-01-24', True)
        self.assertEqual(paid[0]['amount_usd'], '0')

    def test_overlapping_snapshots_and_conflicts(self):
        early = event('2020-07-01', '2020-07-24', '0.45', signal='2020-05-29', end='2020-06-30')
        current = event('2020-07-01', '2020-07-24', '0.45', signal='2020-06-30', end='2020-07-31')
        pos = {('H', 'TEST'): position(1)}
        s, emitted = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-07-01', ['H'], pos, [early, current])
        self.assertEqual(len(emitted), 1)
        self.assertEqual(len(s['rights']), 1)
        conflict = dict(early, scheduled_date='2020-07-27')
        for records in ([early, conflict], [conflict, current], [early]):
            with self.assertRaises(ledger.Stop):
                accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-07-01', ['H'], pos, records)

    def test_unknown_candidate_and_invalid_lots_stop(self):
        pos = {('H', 'TEST'): position(0)}
        bad = dict(event(), admission='SOURCE_CONDITIONAL', source_status='unresolved_cash_amount_or_payment', cash_failure=True)
        initial = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL)
        original = json.dumps(initial, sort_keys=True)
        with self.assertRaises(ledger.Stop):
            accrue(initial, '2020-01-02', ['H'], pos, [bad])
        self.assertEqual(json.dumps(initial, sort_keys=True), original)
        with self.assertRaises(ledger.Stop):
            accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-02', ['H'],
                                       {('H', 'TEST'): {'quantity': 2, 'complete': True, 'evidence_ref': 'SYNTHETIC',
                                                        'lots': [{'lot_ref': 'A', 'quantity': 1}]}}, [event()])
        with self.assertRaises(ledger.Stop):
            ledger.money(0.52)

    def test_tampered_checkpoint_is_blocked(self):
        state, _ = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-02', ['H'],
                                               {('H', 'TEST'): position(1)}, [event()])
        state, _ = pay(state, '2020-01-02', True)
        changed = json.loads(json.dumps(state))
        changed['rights'][0]['cash_available'] = '0'
        with self.assertRaises(ledger.Stop):
            ledger.open_rights(changed, CAL)
        changed = json.loads(json.dumps(state))
        changed['rights'].append(changed['rights'][0].copy())
        with self.assertRaises(ledger.Stop):
            ledger.open_rights(changed, CAL)

    def test_checkpoint_dates_must_be_trading_sessions(self):
        state, _ = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-03', ['H'],
                          {('H', 'TEST'): position(1)}, [event(origin='2020-01-03', due='2020-01-06')])
        state, _ = pay(state, '2020-01-03', True)
        cases = []
        bad_last = json.loads(json.dumps(state))
        bad_last['last_closed_date'] = '2020-01-04'
        cases.append(bad_last)
        bad_origin = json.loads(json.dumps(state))
        bad_origin['last_closed_date'] = '2020-01-06'
        bad_origin['rights'][0]['origin'] = '2020-01-04'
        for item in bad_origin['rights'][0]['source_signature']:
            if item[0] == 'origin':
                item[1] = '2020-01-04'
        cases.append(bad_origin)
        bad_payment = json.loads(json.dumps(state))
        bad_payment['last_closed_date'] = '2020-01-06'
        right = bad_payment['rights'][0]
        right['status'], right['scheduled_date'], right['paid_date'] = 'PAID_CONDITIONAL', '2020-01-05', '2020-01-05'
        for item in right['source_signature']:
            if item[0] == 'scheduled_date':
                item[1] = '2020-01-05'
        cases.append(bad_payment)
        for changed in cases:
            with self.assertRaises(ledger.Stop):
                ledger.open_rights(changed, CAL)
            with self.assertRaises(ledger.Stop):
                accrue(changed, '2020-01-07', ['H'], {}, [])
            with self.assertRaises(ledger.Stop):
                ledger.gate_ambiguous_basis(changed, 'H', 'TEST', {('H', 'TEST'): position(0)}, ['TEST'],
                                            True, True, 'SYNTHETIC_RELATION', CAL)
    def test_missed_due_date_never_moves_automatically(self):
        s, _ = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-02', ['H'],
                                           {('H', 'TEST'): position(1)}, [event(due='2020-01-05')])
        s, _ = pay(s, '2020-01-02', True)
        before = json.dumps(s, sort_keys=True)
        with self.assertRaises(ledger.Stop):
            accrue(s, '2020-01-06', ['H'], {}, [])
        self.assertEqual(json.dumps(s, sort_keys=True), before)

    def test_calendar_rejects_weekend_but_allows_trading_nonsettlement_day(self):
        s, _ = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-03', ['H'],
                      {('H', 'TEST'): position(1)}, [event(origin='2020-01-03', due='2020-01-04')])
        s, _ = pay(s, '2020-01-03', True)
        with self.assertRaises(ledger.Stop):
            accrue(s, '2020-01-04', ['H'], {}, [])
        forged = json.loads(json.dumps(s))
        forged['active_date'] = '2020-01-04'
        with self.assertRaises(ledger.Stop):
            pay(forged, '2020-01-04', True)
        self.assertFalse(CAL.settlement_day('2020-10-12'))
        trading, _ = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-10-12', ['H'], {}, [])
        trading, paid = pay(trading, '2020-10-12', True)
        self.assertFalse(paid)
        self.assertEqual(trading['last_closed_date'], '2020-10-12')
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'calendar.csv'
            fake.write_text('date,xnys_trading_session,candidate_standard_equity_settlement_day\n2020-01-04,1,1\n', encoding='utf-8')
            with self.assertRaises(ledger.Stop):
                ledger.TradingCalendar(fake)

    def test_calendar_uses_the_same_verified_bytes(self):
        payload = (ROOT / 'research/s04_next/daily_calendar.csv').read_bytes()
        class ChangingPath:
            calls = 0
            def read_bytes(self):
                self.calls += 1
                return payload if self.calls == 1 else b'changed'
        path = ChangingPath()
        verified = ledger.TradingCalendar(path)
        self.assertEqual(path.calls, 1)
        verified.require_trading_session('2020-10-12')

    def test_source_amount_must_equal_raw_record(self):
        e = dict(event(rate='3'), admission='SOURCE_CONDITIONAL', source_status='cash_amount_and_payable_supported',
                 raw_cash_usd='0.615')
        with self.assertRaises(ledger.Stop):
            accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-02', ['H'],
                   {('H', 'TEST'): position(1)}, [e])

    def test_month_boundary_resume_preserves_original_lot(self):
        e = event(origin='2020-01-30', due='2020-02-20', rate='0.38')
        s, _ = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-30', ['H'],
                      {('H', 'TEST'): position(2, 'LOT-ORIGINAL')}, [e])
        s, _ = pay(s, '2020-01-30', True)
        s, _ = accrue(s, '2020-01-31', ['H'], {}, [])
        s, _ = pay(s, '2020-01-31', True)
        restored = json.loads(json.dumps(s))
        continuous, _ = accrue(s, '2020-02-20', ['H'], {}, [])
        continuous, a = pay(continuous, '2020-02-20', True)
        resumed, _ = accrue(restored, '2020-02-20', ['H'], {}, [])
        resumed, b = pay(resumed, '2020-02-20', True)
        self.assertEqual((continuous, a), (resumed, b))
        self.assertEqual(a[0]['amount_usd'], '0.76')
        self.assertEqual(resumed['rights'][0]['lots'][0]['lot_ref'], 'LOT-ORIGINAL')

    def test_retry_from_old_state_requires_caller_deduplication(self):
        old = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL)
        args = (old, '2020-01-02', ['H'], {('H', 'TEST'): position(1)}, [event()])
        first_state, first_events = accrue(*args)
        second_state, second_events = accrue(*args)
        self.assertEqual((first_state, first_events), (second_state, second_events))
        committed, _ = pay(first_state, '2020-01-02', True)
        with self.assertRaises(ledger.Stop):
            accrue(committed, '2020-01-02', ['H'], {('H', 'TEST'): position(1)}, [event()])

    def test_year_end_right_stays_open(self):
        e = event('2020-12-30', '2021-01-14', '0.315', signal='2020-11-30', end='2020-12-30')
        s, _ = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-12-30', ['H'], {('H', 'TEST'): position(2)}, [e])
        s, paid = pay(s, '2020-12-30', True)
        self.assertFalse(paid)
        self.assertEqual(ledger.open_rights(s, CAL)[0]['scheduled_date'], '2021-01-14')
        with self.assertRaises(ledger.Stop):
            accrue(s, '2021-01-04', ['H'], {}, [])

    def test_exact_decimal_without_cent_rounding(self):
        rate = '0.123456789012345678901234567890123456789'
        s, emitted = accrue(ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL), '2020-01-02', ['H'],
                                                  {('H', 'TEST'): position(101)}, [event(rate=rate)])
        self.assertEqual(Fraction(Decimal(emitted[0]['amount_usd'])), Fraction(Decimal(rate)) * 101)
        self.assertEqual(len(s['rights']), 1)

    def test_pfe_gate_requires_zero_positions_and_all_rights(self):
        s = ledger.new_state(True, 'SYNTHETIC_EMPTY_RIGHTS', CAL)
        pos = {('H', 'PFE'): position(0)}
        self.assertEqual(ledger.gate_ambiguous_basis(s, 'H', 'PFE', pos, ['PFE'], True, True, 'SYNTHETIC_RELATION', CAL), 'SKIP_CONDITIONAL_ON_PROOF')
        for bad, complete in (({}, True), ({('H', 'PFE'): position(1)}, True), (pos, False)):
            with self.assertRaises(ledger.Stop):
                ledger.gate_ambiguous_basis(s, 'H', 'PFE', bad, ['PFE'], complete, True, 'SYNTHETIC_RELATION', CAL)
        with self.assertRaises(ledger.Stop):
            ledger.gate_ambiguous_basis(s, 'H', 'PFE', {**pos, ('H', 'CHILD'): position(1)}, ['PFE', 'CHILD'], True, True, 'SYNTHETIC_RELATION', CAL)
        s, _ = accrue(s, '2020-01-02', ['H'], pos, [event(sid='PFE')])
        s, _ = pay(s, '2020-01-02', True)
        with self.assertRaises(ledger.Stop):
            ledger.gate_ambiguous_basis(s, 'H', 'PFE', pos, ['PFE'], True, True, 'SYNTHETIC_RELATION', CAL)
        s, _ = accrue(s, '2020-01-24', ['H'], {}, [])
        s, _ = pay(s, '2020-01-24', True)
        self.assertEqual(s['rights'][0]['actual_credit'], 'UNKNOWN')
        self.assertEqual(ledger.gate_ambiguous_basis(s, 'H', 'PFE', pos, ['PFE'], True, True,
                                                    'SYNTHETIC_RELATION', CAL), 'SKIP_CONDITIONAL_ON_PROOF')
        with self.assertRaises(ledger.Stop):
            ledger.gate_ambiguous_basis(ledger.new_state(True, 'SYNTHETIC', CAL), 'H', 'PFE', pos, ['PFE'], True, True, 'UNKNOWN', CAL)


if __name__ == '__main__':
    unittest.main(verbosity=2)
