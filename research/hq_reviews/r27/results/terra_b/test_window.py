#!/usr/bin/env python3
"""Изолированные проверки одного окна"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures
import window


ROOT = Path(__file__).resolve().parents[5]
CAT = window.Catalog(ROOT)


def initial(signal, model='H', scope='SYNTHETIC'):
    state = CAT.ledger.new_state(True, 'SYNTHETIC_EMPTY', CAT.calendar)
    state['last_closed_date'] = signal
    payload = window.checkpoint(CAT, model, state, scope, True, 'SYNTHETIC_FULL_QUEUE')
    return payload, window.sha(payload)


def positions(model, scope, q_by_sid):
    def provide(session):
        signal = next(s for s, days in CAT.sessions.items() if session in days)
        values = {**{sid: 0 for sid in CAT.universe[signal]}, **q_by_sid}
        value = dict(model=model, date=session, complete=True, evidence_ref='SYNTHETIC_COMPLETE_POSITIONS',
                     scope=scope, positions={sid: {'quantity': qty} for sid, qty in values.items()})
        payload = window.encode(value)
        return payload, window.sha(payload)
    return provide


def phases(model='H', scope='SYNTHETIC'):
    def provide(session):
        payload = window.encode(dict(model=model, date=session, complete=True, evidence_ref='SYNTHETIC_PHASE', scope=scope))
        return payload, window.sha(payload)
    return provide


def process(catalog, model, signal, end, cp, pin, positions_provider, phase_provider, **options):
    asof = json.loads(cp)['asof']
    days = [d for d in catalog.sessions[signal] if asof < d <= end]
    sources = options.get('synthetic_rows', [])
    event_days = {r['date'] for r in sources if r['signal'] == signal and r['date'] in days
                  and r['cash_failure'] == 'False' and r['basis_failure'] == 'False' and r['usability'] == 'CONDITIONAL'}
    position_pins = {d: positions_provider(d)[1] for d in event_days}
    phase_pins = {d: phase_provider(d)[1] for d in days}
    return window.process_window(catalog, model, signal, end, cp, pin, positions_provider, phase_provider,
                                 position_pins=position_pins, phase_pins=phase_pins, **options)


class WindowTests(unittest.TestCase):
    def test_hash_and_complete_checkpoint(self):
        cp, pin = initial('2019-12-31')
        with self.assertRaises(window.Stop):
            window.restore_checkpoint(CAT, 'H', cp, '0' * 64)
        data = json.loads(cp)
        data['queue_complete'] = False
        corrupted = window.encode(data)
        with self.assertRaises(window.Stop):
            window.restore_checkpoint(CAT, 'H', corrupted, window.sha(corrupted))
        with self.assertRaises(window.Stop):
            window.restore_checkpoint(CAT, 'B', cp, pin)

    def test_one_book_only(self):
        s = CAT.ledger.new_state(True, 'SYNTHETIC', CAT.calendar)
        e = window.synthetic_row('2019-12-31', '2020-01-02', 'X', '0.5', '2020-01-24')
        event = window.ledger_event(e, '2020-01-31', 'SYNTHETIC')
        s, _ = CAT.ledger.accrue_before_trades(s, '2020-01-02', ['B'], {('B', 'X'): {'complete': True, 'quantity': 1, 'evidence_ref': 'SYNTHETIC'}}, [event], CAT.calendar)
        s, _ = CAT.ledger.pay_after_trades(s, '2020-01-02', True, CAT.calendar)
        with self.assertRaises(window.Stop):
            window.checkpoint(CAT, 'H', s, 'SYNTHETIC', True, 'SYNTHETIC')

    def test_synthetic_right_cannot_enter_external_or_archive_scope(self):
        cases = [('2020-09-30', '2020-10-08', '2020-10-30', 'CUSIP.00206R102', '0.52', '2020-11-02', 1),
                 ('2020-10-30', '2020-11-05', '2020-11-16', 'CUSIP.717081103', '0.38', '2020-12-01', 0)]
        for signal, origin, end, sid, rate, due, qty in cases:
            result = fixtures.synthetic_right(CAT, signal, origin, end, sid, rate, due, qty)
            doc = json.loads(result['checkpoint'])
            for scope in ('ARCHIVE', 'EXTERNAL'):
                with self.subTest(sid=sid, scope=scope):
                    with self.assertRaisesRegex(window.Stop, 'source_provenance_or_scope_mismatch'):
                        window.checkpoint(CAT, 'H', doc['ledger_state'], scope, True, 'INDEPENDENT_REFERENCE')
                    doc['scope'] = scope
                    forged = window.encode(doc)
                    with self.assertRaisesRegex(window.Stop, 'source_provenance_or_scope_mismatch'):
                        window.restore_checkpoint(CAT, 'H', forged, window.sha(forged))
            if sid == 'CUSIP.00206R102':
                signature = doc['ledger_state']['rights'][0]['source_signature']
                fields = {'admission': 'SOURCE_CONDITIONAL', 'source_status': 'cash_amount_and_payable_supported',
                          'raw_cash_usd': rate}
                doc['ledger_state']['rights'][0]['source_signature'] = [[k, fields.get(k, v)] for k, v in signature]
                with self.assertRaisesRegex(window.Stop, 'source_provenance_or_scope_mismatch'):
                    window.checkpoint(CAT, 'H', doc['ledger_state'], 'EXTERNAL', True, 'INDEPENDENT_REFERENCE')

    def test_supported_event_and_sidecar(self):
        cp, pin = initial('2019-12-31')
        row = window.synthetic_row('2019-12-31', '2020-01-02', 'X', '0.45', '2020-01-24')
        result = process(CAT, 'H', '2019-12-31', '2020-01-03', cp, pin,
                                       positions('H', 'SYNTHETIC', {'X': 2}), phases(), synthetic_rows=[row])
        self.assertEqual(result['status'], 'CONDITIONAL')
        self.assertEqual(result['events'][0]['amount_usd'], '0.9')
        self.assertEqual((result['event_terms'][0]['planned'], result['event_terms'][0]['per_share']), ('2020-01-24', '0.45'))
        self.assertEqual(result['actual_cash_available'], 'UNKNOWN')

    def test_stop_flag_before_position_provider(self):
        cp, pin = initial('2020-02-28')
        row = window.synthetic_row('2020-02-28', '2020-03-13', 'CUSIP.233331107', '1.0125', '2020-04-15')
        row.update(cash_failure='True', usability='STOP')
        def poison(_):
            raise AssertionError('quantity was read')
        result = process(CAT, 'H', '2020-02-28', '2020-03-13', cp, pin,
                                       poison, phases(), synthetic_rows=[row])
        self.assertEqual((result['status'], result['stop']['reason']), ('STOP', 'source_stop_before_quantity'))
        self.assertEqual(result['stop']['security_id'], 'CUSIP.233331107')

    def test_missing_position_or_phase_stops_atomically(self):
        cp, pin = initial('2019-12-31')
        row = window.synthetic_row('2019-12-31', '2020-01-02', 'X', '0.45', '2020-01-24')
        result = process(CAT, 'H', '2019-12-31', '2020-01-03', cp, pin,
                                       positions('H', 'SYNTHETIC', {}), phases(), synthetic_rows=[row])
        self.assertEqual((result['status'], result['stop']['reason']), ('STOP', 'missing_explicit_position'))
        self.assertEqual(result['events'], [])
        def incomplete(session):
            data = window.encode(dict(model='H', date=session, complete=False, evidence_ref='SYNTHETIC', scope='SYNTHETIC'))
            return data, window.sha(data)
        result = process(CAT, 'H', '2019-12-31', '2020-01-03', cp, pin,
                                       positions('H', 'SYNTHETIC', {'X': 1}), incomplete, synthetic_rows=[row])
        self.assertEqual(result['status'], 'STOP')
        self.assertEqual(result['events'], [])
        self.assertEqual(window.restore_checkpoint(CAT, 'H', result['checkpoint'], window.sha(result['checkpoint']))['asof'], '2019-12-31')

    def test_unknown_quantity_in_complete_inventory_is_not_zero(self):
        cp, pin = initial('2019-12-31')
        row = window.synthetic_row('2019-12-31', '2020-01-02', 'X', '0.45', '2020-01-24')
        original = positions('H', 'SYNTHETIC', {'X': 1})
        def altered(session):
            data, _ = original(session)
            doc = json.loads(data)
            doc['positions'][CAT.universe['2019-12-31'][0]]['quantity'] = None
            data = window.encode(doc)
            return data, window.sha(data)
        result = process(CAT, 'H', '2019-12-31', '2020-01-03', cp, pin,
                                       altered, phases(), synthetic_rows=[row])
        self.assertEqual(result['status'], 'STOP')
        self.assertEqual(result['stop']['reason'], 'unknown_or_invalid_inventory_quantity')
        self.assertEqual(result['events'], [])

    def test_partial_inventory_and_missing_provider_data_stop(self):
        cp, pin = initial('2019-12-31')
        row = window.synthetic_row('2019-12-31', '2020-01-02', 'X', '0.45', '2020-01-24')
        original = positions('H', 'SYNTHETIC', {'X': 0})
        def partial(session):
            data, _ = original(session)
            doc = json.loads(data)
            del doc['positions'][CAT.universe['2019-12-31'][0]]
            data = window.encode(doc)
            return data, window.sha(data)
        result = process(CAT, 'H', '2019-12-31', '2020-01-02', cp, pin,
                         partial, phases(), synthetic_rows=[row])
        self.assertEqual((result['status'], result['stop']['reason']), ('STOP', 'incomplete_security_inventory'))
        def missing(_):
            raise FileNotFoundError('missing position snapshot')
        phase = phases()
        result = window.process_window(CAT, 'H', '2019-12-31', '2020-01-02', cp, pin,
                                       missing, phase, position_pins={},
                                       phase_pins={'2020-01-02': phase('2020-01-02')[1]}, synthetic_rows=[row])
        self.assertEqual(result['status'], 'STOP')
        self.assertIn('missing position snapshot', result['stop']['reason'])
        self.assertEqual(result['events'], [])

    def test_self_rehashed_position_cannot_replace_independent_pin(self):
        cp, pin = initial('2019-12-31')
        row = window.synthetic_row('2019-12-31', '2020-01-02', 'X', '0.45', '2020-01-24')
        trusted = positions('H', 'SYNTHETIC', {'X': 1})
        expected = {'2020-01-02': trusted('2020-01-02')[1]}
        def altered(session):
            data, _ = trusted(session)
            doc = json.loads(data)
            doc['positions']['X']['quantity'] = 0
            data = window.encode(doc)
            return data, window.sha(data)
        phase = phases()
        phase_pins = {d: phase(d)[1] for d in ('2020-01-02', '2020-01-03')}
        result = window.process_window(CAT, 'H', '2019-12-31', '2020-01-03', cp, pin,
                                       altered, phase, position_pins=expected, phase_pins=phase_pins,
                                       synthetic_rows=[row])
        self.assertEqual((result['status'], result['stop']['reason']), ('STOP', 'sha256_mismatch'))
        self.assertEqual(result['events'], [])

    def test_repeat_adjacent_windows_and_conflict(self):
        cp, pin = initial('2020-06-30')
        previous = window.synthetic_row('2020-05-29', '2020-07-01', 'X', '0.45', '2020-07-24')
        current = window.synthetic_row('2020-06-30', '2020-07-01', 'X', '0.45', '2020-07-24')
        result = process(CAT, 'H', '2020-06-30', '2020-07-01', cp, pin,
                                       positions('H', 'SYNTHETIC', {'X': 1}), phases(), synthetic_rows=[previous, current])
        self.assertEqual((result['status'], len(result['events'])), ('CONDITIONAL', 1))
        changed = dict(previous, cash_per_share_usd='0.5', source_cash_usd='0.5')
        result = process(CAT, 'H', '2020-06-30', '2020-07-01', cp, pin,
                                       positions('H', 'SYNTHETIC', {'X': 1}), phases(), synthetic_rows=[changed, current])
        self.assertEqual(result['status'], 'STOP')
        self.assertEqual(result['events'], [])

    def test_does_not_skip_sessions_or_mix_window(self):
        cp, pin = initial('2019-12-31')
        result = process(CAT, 'H', '2019-12-31', '2020-01-06', cp, pin,
                                       positions('H', 'SYNTHETIC', {}), phases(), synthetic_rows=[])
        self.assertEqual([x['date'] for x in result['history']], ['2020-01-02', '2020-01-03', '2020-01-06'])
        with self.assertRaises(window.Stop):
            process(CAT, 'H', '2020-01-31', '2020-02-03', cp, pin,
                                  positions('H', 'SYNTHETIC', {}), phases(), synthetic_rows=[])


if __name__ == '__main__':
    unittest.main(verbosity=2)
