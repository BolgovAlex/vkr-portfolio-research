"""Изолированные проверки старых прав и первой остановки R34"""

import copy
import json
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import prior


class PriorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = prior.compute(ROOT)
        sys.path.insert(0, str(ROOT))
        from research.hq_reviews.r30.results.terra_b import session
        from research.hq_reviews.r34 import boundary
        cls.session, cls.boundary = session, boundary
        _, cls.ctx = session._load(ROOT)
        cls.ledger, cls.calendar = cls.ctx.bundle.catalog.ledger, cls.ctx.bundle.catalog.calendar
        cls.accounts, cls.queues, cls.docs = {}, {}, {}
        for model in 'HBM':
            account = (ROOT / f'research/hq_reviews/r34/inputs/{model}.account.json').read_bytes()
            queue = (ROOT / f'research/hq_reviews/r34/inputs/{model}.queue.json').read_bytes()
            cls.accounts[model], cls.queues[model] = account, queue
            _, doc, _ = prior.verify_pair(cls.ctx, model, account, prior.sha(account), queue, prior.sha(queue))
            cls.docs[model] = doc

    def test_exact_eighteen_rights_include_zeros(self):
        expected = {
            'H': {'CUSIP.337932107': '68.25', 'CUSIP.478160104': '18.05'},
            'B': {'CUSIP.337932107': '0', 'CUSIP.478160104': '23.75'},
            'M': {'CUSIP.337932107': '64.35', 'CUSIP.478160104': '18.05'},
        }
        for model in 'HBM':
            rows = [r for r in self.result['rows'] if r['model'] == model]
            self.assertEqual(len(rows), 6)
            self.assertEqual({r['security_id'] for r in rows},
                             {'CUSIP.025537101', 'CUSIP.209115104', 'CUSIP.25746U109',
                              'CUSIP.337932107', 'CUSIP.478160104', 'CUSIP.539830109'})
            for row in rows:
                self.assertEqual(Fraction(row['amount_usd']), Fraction(expected[model].get(row['security_id'], '0')))
                self.assertEqual((row['status_at_2020_02_28'], row['payment_date'], row['actual_credit'],
                                  row['cash_available_date'], row['cash_available_amount']),
                                 ('OPEN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'))

    def test_individual_session_check_differs_from_book_reachability(self):
        for row in self.result['rows']:
            with self.subTest(model=row['model'], security_id=row['security_id']):
                is_fe = row['security_id'] == prior.FE
                self.assertEqual(row['planned_session'], 'NO' if is_fe else 'YES')
                self.assertEqual(row['independent_plan_status'], 'NONSESSION_STOP' if is_fe else 'SESSION_IF_REACHED')
                self.assertEqual(row['conditional_phase'], 'NOT_ON_NONSESSION' if is_fe else
                                 'AFTER_TRADE_PHASE_IF_PREREQUISITES_MET')
                self.assertEqual((row['book_reachability'], row['book_stop_reason']),
                                 ('STOP_2020_03_02', 'overdue_open_right'))
                if is_fe:
                    self.assertEqual(row['planned_date'], '2020-03-01')
                    self.assertEqual(self.calendar._days[row['planned_date']], (False, False))

    def test_three_books_stop_unchanged_including_zero_fe(self):
        checks = self.result['checks']
        self.assertEqual(len(checks), 6)
        for model in 'HBM':
            a, b = [r for r in checks if r['model'] == model]
            for row in (a, b):
                self.assertEqual((row['status'], row['reason'], row['date'], row['last_closed_date']),
                                 ('STOP', 'overdue_open_right', '2020-03-02', '2020-02-28'))
                self.assertEqual(row['queue_before_sha256'], row['queue_after_sha256'])
                self.assertEqual(row['queue_before_sha256'], prior.sha(self.queues[model]))
            self.assertEqual((a['case'], b['case']), ('UNCHANGED', 'HYPOTHETICAL_FULL_SALE'))
            self.assertEqual((a['amount_usd'], b['holding_in_test']), (b['amount_usd'], 0))
        self.assertEqual(next(r['amount_usd'] for r in checks if r['model'] == 'B'), '0')

    def test_sunday_payment_and_monday_shift_are_both_rejected(self):
        for model in 'HBM':
            original = self.docs[model]['ledger_state']
            saved = prior.encode(original)
            with self.assertRaises(self.ledger.Stop):
                self.ledger.pay_after_trades(original, '2020-03-01', True, self.calendar)
            monday = copy.deepcopy(original)
            monday['active_date'] = '2020-03-02'
            with self.assertRaisesRegex(self.ledger.Stop, 'перенос не разрешен'):
                self.ledger.pay_after_trades(monday, '2020-03-02', True, self.calendar)
            self.assertEqual(prior.encode(original), saved)

    def test_sale_after_accrual_does_not_change_isolated_right(self):
        summary = self.result['sale_check']
        self.assertEqual([r['assumed_later_position'] for r in summary], [175, 0])
        self.assertEqual([r['conditional_payment_usd'] for r in summary], ['68.25', '68.25'])
        self.assertTrue(all(r['scope'] == 'SYNTHETIC_TEST_ONLY' for r in summary))
        c, w, f = self.ctx.bundle.catalog, self.ctx.window, self.ctx.bundle.fixtures
        sid = 'TEST.SALE_RIGHT'
        example = f.synthetic_right(c, '2020-02-28', '2020-03-02', '2020-03-03',
                                    sid, '0.39', '2020-03-04', 175)
        checkpoint = example['checkpoint']
        before = prior.sha(checkpoint)
        outputs = []
        for quantity in (175, 0):
            pos = f.positions('H', 'SYNTHETIC', {'2020-03-04': {sid: quantity}}, catalog=c)
            phase = f.phase('H', 'SYNTHETIC')
            result = w.process_window(c, 'H', '2020-02-28', '2020-03-04', checkpoint, w.sha(checkpoint),
                                      pos, phase, position_pins=f.anchors(pos, ['2020-03-04']),
                                      phase_pins=f.anchors(phase, ['2020-03-04']), synthetic_rows=[])
            self.assertEqual(result['status'], 'CONDITIONAL')
            self.assertEqual(result['events'][0]['amount_usd'], '68.25')
            outputs.append(result)
        self.assertEqual(outputs[0]['events'], outputs[1]['events'])
        self.assertEqual(outputs[0]['checkpoint'], outputs[1]['checkpoint'])
        self.assertEqual(prior.sha(checkpoint), before)

    def test_paid_payx_is_not_repeated_in_isolated_fixture(self):
        for model in 'HBM':
            actual = self.docs[model]['ledger_state']
            saved = prior.encode(actual)
            isolated = copy.deepcopy(actual)
            isolated['rights'] = [r for r in isolated['rights'] if r['security_id'] != prior.FE]
            isolated['active_date'] = '2020-03-02'
            old = next(r for r in isolated['rights'] if r['security_id'] == 'CUSIP.704326107')
            self.assertEqual((old['status'], old['paid_date']), ('PAID_CONDITIONAL', '2020-02-20'))
            result, payments = self.ledger.pay_after_trades(isolated, '2020-03-02', True, self.calendar)
            new = next(r for r in result['rights'] if r['security_id'] == 'CUSIP.704326107')
            self.assertEqual(old, new)
            self.assertNotIn('CUSIP.704326107', {p['security_id'] for p in payments})
            self.assertEqual(prior.encode(actual), saved)

    def test_missing_corrupted_or_other_book_queue_is_rejected(self):
        account, queue = self.accounts['H'], self.queues['H']
        with self.assertRaisesRegex(ValueError, 'queue_hash_mismatch'):
            prior.verify_pair(self.ctx, 'H', account, prior.sha(account), None, prior.sha(queue))
        with self.assertRaisesRegex(ValueError, 'queue_hash_mismatch'):
            prior.verify_pair(self.ctx, 'H', account, prior.sha(account), queue + b' ', prior.sha(queue))
        other = self.queues['B']
        with self.assertRaises(ValueError):
            prior.verify_pair(self.ctx, 'H', account, prior.sha(account), other, prior.sha(other))
        changed = json.loads(queue)
        changed['ledger_state']['rights'] = [r for r in changed['ledger_state']['rights']
                                              if r['security_id'] != prior.FE]
        changed = prior.encode(changed)
        with self.assertRaisesRegex(ValueError, 'open_keys_mismatch'):
            prior.verify_pair(self.ctx, 'H', account, prior.sha(account), changed, prior.sha(changed))

    def test_forecast_swap_after_prepare_is_rejected(self):
        original = self.boundary.prepare
        def altered(model):
            slot, handoff, bound = original(model)
            bound.packet.files['forecast.json'] += b' '
            return slot, handoff, bound
        with patch.object(self.boundary, 'prepare', altered):
            with self.assertRaisesRegex(ValueError, 'bound_hash_mismatch'):
                prior.compute(ROOT)

    def test_all_recorded_versions_match_pinned_bytes(self):
        versions = self.result['input_versions']
        self.assertGreaterEqual(len(versions), 120)
        for path, digest in versions.items():
            with self.subTest(path=path):
                self.assertEqual(prior.sha((ROOT / path).read_bytes()), digest)
        for path in (prior.HANDOFF, prior.KIT, prior.NEXT,
                     'research/hq_reviews/r34/boundary.py', 'research/hq_reviews/r34/ledger.py',
                     'research/hq_reviews/r30/results/terra_b/session.py',
                     'research/hq_reviews/r26/results/terra_b/ledger.py'):
            self.assertIn(path, versions)


if __name__ == '__main__':
    unittest.main()
