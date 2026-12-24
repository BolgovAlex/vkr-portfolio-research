"""Проверки очереди прав фиксированных книг за февраль"""

import json
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run

LNT = 'CUSIP.018802108'
PAYX = 'CUSIP.704326107'
COST = 'CUSIP.22160K105'
FE = 'CUSIP.337932107'
AEP = 'CUSIP.025537101'
ED = 'CUSIP.209115104'
JNJ = 'CUSIP.478160104'
D = 'CUSIP.25746U109'
LMT = 'CUSIP.539830109'


class RightsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run.calculate(ROOT)
        pins = run.Pins(ROOT)
        cls.february = run.prepare(pins)
        cls.meta = {r['date']: r for r in pins.csv(run.FEBRUARY)}
        cls.documents = {day: source for day, source, _ in cls.february.documents()}
        cls.provider = run.own_provider(ROOT)
        cls.ledger = run._account_ledger(pins)
        cls.calendar = run.account_calendar(pins, cls.ledger)
        cls.bundle = run._bundle(pins)
        cls.slots = {r['model']: r for r in pins.csv(run.SLOTS)
                     if r['signal'] == run.SIGNAL and r['path'] == 'nominal'}
        cls.accounts, cls.queues, cls.positions = {}, {}, {}
        balances = run.index(pins.csv(run.BALANCES), ('model', 'signal'))
        for model in 'HBM':
            pair, pin = cls.february.load(model, ROOT / run.R33 / 'inputs')
            ref = balances[(model, run.SIGNAL)]
            account, _, positions = run.verify_pair(cls.bundle, cls.ledger, cls.calendar, model,
                                                     pair.account, ref['account_sha256'], pair.queue,
                                                     ref['queue_sha256'])
            cls.accounts[model], cls.queues[model], cls.positions[model] = pair.account, pair.queue, positions

    def transition(self, model, day, queue):
        return run.process_day(self.bundle, self.provider, self.slots[model], day,
                               self.documents[day], self.meta[day]['source_sha256'],
                               queue, run.sha(queue), self.positions[model])

    def test_exact_initial_and_final_rights_including_zero(self):
        rights = self.result['rights']
        self.assertEqual(len(rights), 27)
        for model, expected in (('H', '86.3'), ('B', '23.75'), ('M', '82.4')):
            with self.subTest(model=model):
                rows = [r for r in rights if r['model'] == model]
                self.assertEqual(len(rows), 9)
                self.assertEqual(sum(r['entry'] == 'OPEN_AT_2020_02_03' for r in rows), 2)
                self.assertEqual(sum(r['entry'] == 'NEW_IN_WINDOW' for r in rows), 7)
                opened = [r for r in rows if r['status_at_2020_02_28'] == 'OPEN']
                self.assertEqual(len(opened), 6)
                self.assertEqual(sum((Fraction(r['amount_usd']) for r in opened), Fraction(0)), Fraction(expected))
                self.assertTrue(all(r['actual_credit'] == r['cash_available'] == 'UNKNOWN' for r in rows))
                by_sid = {r['security_id']: r for r in rows}
                self.assertEqual((by_sid[LNT]['amount_usd'], by_sid[LNT]['paid_date']), ('0', '2020-02-18'))
                self.assertEqual(by_sid[COST]['paid_date'], '2020-02-21')
                self.assertEqual((by_sid[LMT]['origin'], by_sid[LMT]['amount_usd']), ('2020-02-28', '0'))

    def test_independent_current_quantities_and_two_february_six_events(self):
        expected = {
            'H': {COST: (0, '0'), FE: (175, '68.25'), JNJ: (19, '18.05')},
            'B': {COST: (0, '0'), FE: (0, '0'), JNJ: (25, '23.75')},
            'M': {COST: (0, '0'), FE: (165, '64.35'), JNJ: (19, '18.05')},
        }
        for model in 'HBM':
            rows = {r['security_id']: r for r in self.result['rights'] if r['model'] == model}
            self.assertEqual({sid for sid, row in rows.items() if row['origin'] == '2020-02-06'}, {COST, FE})
            for sid, (qty, value) in expected[model].items():
                self.assertEqual((rows[sid]['quantity_before'], rows[sid]['amount_usd']), (qty, value))
            self.assertEqual({sid for sid in (AEP, ED, D, LMT) if rows[sid]['quantity_before'] == 0},
                             {AEP, ED, D, LMT})

    def test_weekend_planned_date_is_not_shifted_or_paid(self):
        self.assertEqual(self.bundle.catalog.calendar._days.get('2020-03-01'), (False, False))
        for row in self.result['rights']:
            if row['security_id'] == FE:
                self.assertEqual((row['planned_date'], row['planned_weekday'], row['status_at_2020_02_28'],
                                  row['paid_date']), ('2020-03-01', 'Sunday', 'OPEN', ''))

    def test_daily_conservation_and_single_payments(self):
        for model in 'HBM':
            rows = [r for r in self.result['payments'] if r['model'] == model]
            self.assertEqual(len(rows), 19)
            self.assertEqual((rows[0]['date'], rows[0]['status'], rows[0]['open_right_count']),
                             ('2020-02-03', 'OPENING_ONLY', 2))
            seen = set()
            for previous, current in zip(rows, rows[1:]):
                self.assertEqual(current['previous_date'], previous['date'])
                self.assertEqual(current['queue_before_sha256'], previous['queue_after_sha256'])
                self.assertEqual(Fraction(current['open_right_usd']), Fraction(previous['open_right_usd'])
                                 + Fraction(current['new_right_usd']) - Fraction(current['payment_usd']))
                for key in filter(None, current['payment_keys'].split('|')):
                    self.assertNotIn(key, seen)
                    seen.add(key)
                self.assertEqual((current['actual_credit'], current['cash_available']), ('UNKNOWN', 'UNKNOWN'))
            self.assertEqual(seen, {LNT + ':2020-01-30', PAYX + ':2020-01-31', COST + ':2020-02-06'})
            payment = next(r for r in rows if r['date'] == '2020-02-20')
            self.assertEqual(Fraction(payment['payment_usd']), Fraction('71.92' if model == 'H' else '72.54'))

    def test_corrupt_missing_or_rehashed_day_does_not_change_queue(self):
        model = 'H'
        queue = self.queues[model]
        saved = run.sha(queue)
        day = '2020-02-04'
        for raw, pin in ((b'', self.meta[day]['source_sha256']),
                         (self.documents[day] + b' ', run.sha(self.documents[day] + b' '))):
            with self.subTest(raw=raw):
                with self.assertRaises(run.RightsStop) as caught:
                    run.process_day(self.bundle, self.provider, self.slots[model], day, raw, pin,
                                    queue, saved, self.positions[model])
                self.assertEqual((caught.exception.status, caught.exception.last_closed_date), ('STOP', '2020-02-03'))
                self.assertEqual(caught.exception.key, dict(path='nominal', model='H', signal='2020-01-31', date=day))
                self.assertEqual(run.sha(queue), saved)
        with self.assertRaises(self.provider.TermsStop):
            self.provider.provide(self.slots[model], '2020-02-17', b'', '')

    def test_changed_rate_and_repeat_day_are_rejected_without_new_snapshot(self):
        model = 'H'
        queue = self.queues[model]
        for day in ('2020-02-04', '2020-02-05'):
            queue, _, _, _ = self.transition(model, day, queue)
        before = run.sha(queue)
        doc = json.loads(self.documents['2020-02-06'])
        next(row for row in doc['events'] if row['security_id'] == FE)['cash_per_share_usd'] = '0.40'
        modified = run.encode(doc)
        with self.assertRaises(run.RightsStop) as caught:
            run.process_day(self.bundle, self.provider, self.slots[model], '2020-02-06', modified,
                            run.sha(modified), queue, before, self.positions[model])
        self.assertEqual((caught.exception.reason, caught.exception.last_closed_date),
                         ('source_day_independent_pin_mismatch', '2020-02-05'))
        self.assertEqual(run.sha(queue), before)
        queue, _, _, _ = self.transition(model, '2020-02-06', queue)
        saved = run.sha(queue)
        with self.assertRaisesRegex(run.RightsStop, 'not_the_next_session') as caught:
            self.transition(model, '2020-02-06', queue)
        self.assertEqual(caught.exception.last_closed_date, '2020-02-06')
        self.assertEqual(run.sha(queue), saved)

    def test_repeat_paid_right_is_not_applied_twice(self):
        model = 'H'
        queue = self.queues[model]
        for day in self.meta:
            if '2020-02-04' <= day <= '2020-02-20':
                queue, doc, _, paid = self.transition(model, day, queue)
        self.assertEqual([(r['security_id'], r['origin']) for r in paid], [(PAYX, '2020-01-31')])
        saved = run.sha(queue)
        with self.assertRaisesRegex(run.RightsStop, 'not_the_next_session') as caught:
            self.transition(model, '2020-02-20', queue)
        self.assertEqual(caught.exception.last_closed_date, '2020-02-20')
        self.assertEqual(run.sha(queue), saved)
        rights = [r for r in doc['ledger_state']['rights'] if r['security_id'] == PAYX]
        self.assertEqual((len(rights), rights[0]['status'], rights[0]['paid_date']),
                         (1, 'PAID_CONDITIONAL', '2020-02-20'))
        vz = [r for r in doc['ledger_state']['rights'] if r['security_id'] == 'CUSIP.92343V104'
              and r['origin'] == '2020-01-09']
        self.assertEqual((len(vz), vz[0]['status'], vz[0]['paid_date']),
                         (1, 'PAID_CONDITIONAL', '2020-02-03'))

    def test_untrusted_slot_or_queue_does_not_confirm_last_closed_date(self):
        model, day, queue = 'H', '2020-02-04', self.queues['H']
        for invalid_slot, payload, expected_sha in (
            (dict(self.slots[model], path='zero'), queue, run.sha(queue)),
            (self.slots['B'], queue, run.sha(queue)),
            (self.slots[model], queue + b' ', run.sha(queue)),
        ):
            with self.subTest(slot=invalid_slot['slot'], path=invalid_slot['path'], changed=payload != queue):
                with self.assertRaises(run.RightsStop) as caught:
                    run.process_day(self.bundle, self.provider, invalid_slot, day, self.documents[day],
                                    self.meta[day]['source_sha256'], payload, expected_sha, self.positions[model])
                self.assertEqual((caught.exception.status, caught.exception.last_closed_date), ('STOP', 'UNKNOWN'))
                self.assertEqual(caught.exception.key['date'], day)

    def test_outside_scope_queue_does_not_confirm_last_closed_date(self):
        model, day = 'H', '2020-02-04'
        for case in ('external', 'outside_window'):
            with self.subTest(case=case):
                doc = json.loads(self.queues[model])
                if case == 'external':
                    doc['scope'] = 'EXTERNAL'
                else:
                    doc['asof'] = doc['ledger_state']['last_closed_date'] = '2020-03-02'
                queue = run.encode(doc)
                self.bundle.window.restore_checkpoint(self.bundle.catalog, model, queue, run.sha(queue))
                with self.assertRaisesRegex(run.RightsStop, 'queue_outside_r33_scope') as caught:
                    run.process_day(self.bundle, self.provider, self.slots[model], day, self.documents[day],
                                    self.meta[day]['source_sha256'], queue, run.sha(queue), self.positions[model])
                self.assertEqual((caught.exception.status, caught.exception.last_closed_date), ('STOP', 'UNKNOWN'))

    def test_negative_controls_report_unchanged_queue_and_last_date(self):
        rows = {r['case']: r for r in self.result['negative']}
        self.assertEqual(set(rows), {'missing_day_document', 'changed_rate_rehashed', 'repeat_payx_payment_day'})
        self.assertEqual([rows[k]['last_closed_date'] for k in ('missing_day_document', 'changed_rate_rehashed',
                                                                  'repeat_payx_payment_day')],
                         ['2020-02-03', '2020-02-05', '2020-02-20'])
        for row in rows.values():
            self.assertEqual((row['status'], row['new_snapshot']), ('STOP', 'NOT_ISSUED'))
            self.assertEqual(row['queue_sha_before'], row['queue_sha_after'])

    def test_build_stops_on_missing_or_changed_document_at_expected_day(self):
        cases = (
            ('skip', '2020-02-03', 'missing_or_out_of_order_day_document', 'UNKNOWN'),
            ('skip', '2020-02-06', 'missing_or_out_of_order_day_document', '2020-02-05'),
            ('skip', '2020-02-28', 'missing_day_document', '2020-02-27'),
            ('source', '2020-02-06', 'document_hash_mismatch', '2020-02-05'),
            ('prices', '2020-02-06', 'document_hash_mismatch', '2020-02-05'),
            ('raise', '2020-02-06', 'day_document_unavailable', '2020-02-05'),
        )
        original_prepare, original_process = run.prepare, run.process_day
        for action, failed_day, reason, last in cases:
            with self.subTest(action=action, date=failed_day):
                visited = []

                def altered_prepare(pins):
                    february = original_prepare(pins)
                    documents = february.documents

                    def altered_documents():
                        for day, source, prices in documents():
                            if day == failed_day:
                                if action == 'skip':
                                    continue
                                if action == 'source':
                                    source += b' '
                                if action == 'prices':
                                    prices += b' '
                                if action == 'raise':
                                    raise OSError('document unavailable')
                            yield day, source, prices

                    february.documents = altered_documents
                    return february

                def observed_process(*args, **kwargs):
                    visited.append((args[2]['model'], args[3]))
                    return original_process(*args, **kwargs)

                with patch.object(run, 'prepare', altered_prepare), patch.object(run, 'process_day', observed_process):
                    with self.assertRaises(run.RightsStop) as caught:
                        run.calculate(ROOT)
                error = caught.exception
                self.assertEqual((error.status, error.reason, error.last_closed_date), ('STOP', reason, last))
                self.assertEqual(error.key, dict(path='nominal', model='ALL', signal=run.SIGNAL, date=failed_day))
                self.assertNotIn(failed_day, {day for _, day in visited})

    def test_missing_old_right_or_paid_record_fails_pair_verification(self):
        model = 'H'
        queue = self.queues[model]
        for sid, reason in ((PAYX, 'opening_rights_key_mismatch'), ('CUSIP.92343V104', 'opening_paid_rights_mismatch')):
            with self.subTest(security_id=sid):
                doc = json.loads(queue)
                doc['ledger_state']['rights'] = [r for r in doc['ledger_state']['rights'] if r['security_id'] != sid]
                altered = run.encode(doc)
                with self.assertRaisesRegex(ValueError, reason):
                    run.verify_pair(self.bundle, self.ledger, self.calendar, model, self.accounts[model],
                                    run.sha(self.accounts[model]), altered, run.sha(altered))


if __name__ == '__main__':
    unittest.main()
