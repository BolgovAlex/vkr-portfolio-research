"""Проверки связи сроков с разрешенными свидетельствами и открытыми правами"""

import copy
import csv
import io
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import calendar_audit as calendar
import evidence


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.calendar = calendar.compute(ROOT)
        cls.result = evidence.compute(ROOT, cls.calendar)
        cls.rows = cls.result['rows']
        cls.prior = evidence.csv_rows((ROOT / evidence.PRIOR).read_bytes())
        cls.d20 = (ROOT / evidence.D20).read_bytes()

    def test_all_relevant_keys_and_unresolved_split_are_retained(self):
        counts = {kind: sum(r['record_type'] == kind for r in self.rows)
                  for kind in ('BETWEEN_EVENT', 'UNKNOWN_PLAN_EVENT', 'UNRESOLVED_SPLIT_EVENT', 'OPEN_RIGHT')}
        self.assertEqual(counts, {'BETWEEN_EVENT': 4, 'UNKNOWN_PLAN_EVENT': 13,
                                  'UNRESOLVED_SPLIT_EVENT': 1, 'OPEN_RIGHT': 18})
        split = next(r for r in self.rows if r['record_type'] == 'UNRESOLVED_SPLIT_EVENT')
        self.assertEqual((split['security_id'], split['source_usability'], split['planned_date']),
                         (evidence.PFE, 'STOP', 'UNKNOWN'))
        self.assertEqual(split['d20_match'], 'NOT_CHECKED')
        self.assertIn('DISTRIBUTION_COMPONENTS_AND_SHARE_BASIS', split['missing_confirmations'])
        unresolved = [r for r in self.rows if r['record_type'] in ('UNKNOWN_PLAN_EVENT', 'UNRESOLVED_SPLIT_EVENT')]
        self.assertEqual(sum(r['d20_match'] == 'MATCH' for r in unresolved), 3)
        self.assertTrue(all(r['source_usability'] == 'STOP' and r['planned_date'] == 'UNKNOWN'
                            for r in unresolved))
        matched = [r for r in unresolved if r['d20_match'] == 'MATCH']
        self.assertTrue(all('RECONCILE_SOURCE_STOP_WITH_D20_TERMS' in r['missing_confirmations']
                            and r['d20_issuer_paid_date'] == 'UNKNOWN' for r in matched))
        self.assertEqual({(r['symbol'], r['origin'], r['d20_planned_date']) for r in matched},
                         {('MRK', '2020-06-12', '2020-07-07'), ('T', '2020-10-08', '2020-11-02'),
                          ('MRK', '2020-12-14', '2021-01-08')})
        for row in self.rows:
            self.assertEqual((row['actual_account_credit'], row['actual_cash_available']), ('UNKNOWN', 'UNKNOWN'))

    def test_between_sessions_do_not_turn_period_or_plan_into_paid_date(self):
        rows = {(r['symbol'], r['origin']): r for r in self.rows if r['record_type'] == 'BETWEEN_EVENT'}
        self.assertEqual(set(rows), {('FE', '2020-02-06'), ('D', '2020-06-04'),
                                     ('D', '2020-09-03'), ('D', '2020-12-03')})
        fe = rows['FE', '2020-02-06']
        self.assertEqual((fe['previous_session'], fe['planned_date'], fe['next_session']),
                         ('2020-02-28', '2020-03-01', '2020-03-02'))
        self.assertEqual((fe['d20_match'], fe['d20_issuer_paid_date'], fe['d20_issuer_paid_period']),
                         ('MATCH', 'UNKNOWN', '2020-Q1'))
        self.assertEqual(fe['open_28feb_models'], 'H|B|M')
        self.assertEqual((fe['d20_identity_status'], fe['d20_ex_scope']),
                         ('SAME_ISIN_OTHER_VENUE', 'OTHER_VENUE_SAME_ISIN'))
        self.assertIn('ISSUER_ORIGINAL_DECLARATION_OR_CERTIFIED_COPY', fe['missing_confirmations'])
        for key in (('D', '2020-06-04'), ('D', '2020-09-03')):
            self.assertEqual((rows[key]['d20_match'], rows[key]['d20_issuer_paid_date'], rows[key]['model']),
                             ('NOT_FOUND_IN_D20', 'UNKNOWN', 'NOT_EVALUATED'))
            self.assertEqual(rows[key]['open_28feb_models'], 'NO_MATCH_IN_PRIOR')
        december = rows['D', '2020-12-03']
        self.assertEqual((december['d20_match'], december['d20_issuer_terms_status'],
                          december['d20_issuer_paid_date']), ('MATCH', 'ISSUER_DOCUMENT_CAPTURED', 'UNKNOWN'))
        self.assertEqual((december['previous_session'], december['next_session']), ('2020-12-18', '2020-12-21'))
        self.assertEqual(december['d20_plan_comparison'], 'MATCH')
        self.assertEqual(december['open_amount_usd'], 'NOT_EVALUATED')

    def test_open_rights_are_matched_by_full_event_and_keep_zero(self):
        opened = [r for r in self.rows if r['record_type'] == 'OPEN_RIGHT']
        fe = {r['model']: r for r in opened if r['security_id'] == evidence.FE}
        self.assertEqual({m: r['open_amount_usd'] for m, r in fe.items()}, {'H': '68.25', 'B': '0', 'M': '64.35'})
        self.assertTrue(all(r['book_stop_reason'] == 'overdue_open_right' and r['prior_open_status'] == 'OPEN'
                            for r in opened))
        self.assertIn('ACCOUNT_SPECIFIC_ZERO_RIGHT_RECONCILIATION_AND_AUTHORIZED_CLOSURE',
                      fe['B']['missing_confirmations'])
        self.assertIn('NO_NONZERO_TRANSFER_INFERRED', fe['B']['missing_confirmations'])
        self.assertTrue(all('EXACTLY_ONCE_ATOMIC_CLOSE_WITH_REFERENCE' in r['missing_confirmations'] for r in opened))
        jnj = [r for r in opened if r['symbol'] == 'JNJ']
        self.assertEqual(len(jnj), 3)
        self.assertTrue(all(r['d20_match'] == 'MATCH' and r['d20_issuer_paid_date'] == 'UNKNOWN' for r in jnj))
        dominion = [r for r in opened if r['symbol'] == 'D']
        self.assertTrue(all(r['origin'] == '2020-02-27' and r['d20_match'] == 'NOT_FOUND_IN_D20'
                            for r in dominion))

    def test_d20_match_requires_exact_identifier_and_event_date(self):
        keys = {(evidence.FE, '2020-02-06'), ('CUSIP.25746U109', '2020-06-04'),
                ('CUSIP.25746U109', '2020-12-03')}
        result = evidence.select_d20(self.d20, keys)
        self.assertEqual(set(result), {(evidence.FE, '2020-02-06'), ('CUSIP.25746U109', '2020-12-03')})
        self.assertEqual(result[evidence.FE, '2020-02-06'][0], 5)
        self.assertEqual(result['CUSIP.25746U109', '2020-12-03'][0], 45)

    def test_duplicate_matching_d20_row_stops(self):
        reader = csv.DictReader(io.StringIO(self.d20.decode('utf-8'), newline=''))
        matched = next(r for r in reader if (r['security_id'], r['ex_date']) == (evidence.FE, '2020-02-06'))
        stream = io.StringIO(newline='')
        writer = csv.DictWriter(stream, fieldnames=reader.fieldnames, lineterminator='\n')
        writer.writeheader()
        writer.writerows((matched, matched))
        with self.assertRaisesRegex(ValueError, 'ambiguous_d20_match'):
            evidence.select_d20(stream.getvalue().encode(), {(evidence.FE, '2020-02-06')})

    def test_duplicate_or_inconsistent_open_right_stops(self):
        with self.assertRaisesRegex(ValueError, 'duplicate_open_right'):
            evidence.analyze(self.calendar['rows'], self.calendar['excluded'], self.prior + [self.prior[0]], self.d20)
        changed = copy.deepcopy(self.prior)
        changed[0]['amount_usd'] = '0'
        with self.assertRaisesRegex(ValueError, 'open_right_amount_mismatch'):
            evidence.analyze(self.calendar['rows'], self.calendar['excluded'], changed, self.d20)

    def test_input_versions_are_checked(self):
        self.assertEqual(self.result['input_versions'], evidence.INPUT_PINS)
        for path, digest in evidence.INPUT_PINS.items():
            self.assertEqual(evidence.sha((ROOT / path).read_bytes()), digest)
            with self.assertRaisesRegex(ValueError, 'input_hash_mismatch'):
                evidence.read_pinned(ROOT, path, '0' * 64)


if __name__ == '__main__':
    unittest.main()
