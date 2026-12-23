"""Проверки условных последствий на одну акцию, без модельного пути"""

import csv
import hashlib
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import financial


class FinancialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = financial.build(ROOT)
        cls.rows = cls.result['dependencies']
        cls.t = cls.result['t_cases']

    def test_exact_14_original_keys_and_closed_status(self):
        with (ROOT / financial.EVENTS).open(encoding='utf-8', newline='') as source:
            expected = {(r['signal'], r['date'], r['security_id']) for r in csv.DictReader(source)}
        actual = {(r['signal'], r['date'], r['security_id']) for r in self.rows}
        self.assertEqual(len(self.rows), 14)
        self.assertEqual(actual, expected)
        for row in self.rows:
            self.assertEqual(row['origin'], row['date'])
            self.assertEqual(row['source_status'], 'STOP')
            self.assertEqual(row['baseline'], 'STOP')
            self.assertEqual(row['authorization'], 'NOT_GRANTED')
            self.assertEqual(row['quantity_asof_event'], 'UNKNOWN')
            self.assertEqual(row['actual_credit'], 'UNKNOWN')
            self.assertEqual(row['available_cash'], 'UNKNOWN')
            self.assertEqual(row['full_nav'], 'UNKNOWN')
            self.assertEqual(row['candidate_known_by_event'], 'UNKNOWN')
            self.assertEqual(row['evidence_table_sha256'], self.result['input_versions'][row['evidence_table']])
            self.assertEqual(set(row), set(self.rows[0]))

    def test_thirteen_planned_payments_cross_the_window(self):
        cash = [r for r in self.rows if r['event_type'] == 'dividends']
        self.assertEqual(len(cash), 13)
        for row in cash:
            self.assertGreater(row['planned_date_candidate'], row['window_end'])
            self.assertEqual(row['rate_unit'], 'USD_PER_SHARE_AT_EX')
            self.assertEqual(row['rate_status'], 'SOURCE_REPORTED_CANDIDATE')
            self.assertEqual(row['planned_new_payment_by_boundary_candidate'], '0')
            self.assertEqual(row['new_right_at_boundary_candidate'], row['rate_per_share_candidate'])
            self.assertEqual(row['hypothetical_quantity_at_all_possible_dates'], '1')
            self.assertGreater(Decimal(row['rate_per_share_candidate']), 0)
            self.assertEqual(row['scope'], 'TEST_ONLY_PER_SHARE')

    def test_mrk_june_and_december_are_distinct_boundaries(self):
        june, = [r for r in self.rows if (r['symbol'], r['date']) == ('MRK', '2020-06-12')]
        self.assertEqual((june['rate_per_share_candidate'], june['window_end'], june['planned_date_candidate']),
                         ('0.61', '2020-06-30', '2020-07-07'))
        self.assertEqual(june['boundary_kind'], 'NEXT_SIGNAL')
        self.assertEqual(june['planned_after_observation'], '0')
        december, = [r for r in self.rows if (r['symbol'], r['date']) == ('MRK', '2020-12-14')]
        self.assertEqual((december['rate_per_share_candidate'], december['window_end'], december['planned_date_candidate']),
                         ('0.65', '2020-12-30', '2021-01-08'))
        self.assertEqual(december['boundary_kind'], 'OBSERVATION_END')
        self.assertEqual(december['planned_after_observation'], '1')
        self.assertEqual(december['new_right_at_boundary_candidate'], '0.65')

    def test_pfe_basis_is_not_a_new_cash_rate_and_old_right_is_separate(self):
        pfe, = [r for r in self.rows if r['security_id'] == financial.PFE]
        self.assertEqual((pfe['event_type'], pfe['source_status'], pfe['baseline']), ('splits', 'STOP', 'STOP'))
        self.assertEqual(pfe['rate_per_share_candidate'], '')
        self.assertEqual(pfe['new_right_per_share_candidate'], 'UNKNOWN')
        self.assertEqual(pfe['new_right_at_boundary_candidate'], 'UNKNOWN')
        self.assertEqual((pfe['old_right_origin'], pfe['old_right_per_prior_share'], pfe['old_right_planned']),
                         ('2020-11-05', '0.38', '2020-12-01'))
        self.assertEqual(pfe['quantity_asof_event'], 'UNKNOWN')

    def test_t_two_dates_are_conditional_not_actual_positions(self):
        t, = [r for r in self.rows if (r['symbol'], r['date']) == ('T', '2020-10-08')]
        self.assertEqual((t['date_status'], t['alternative_date']), ('UNKNOWN_CONFLICT', '2020-10-09'))
        self.assertEqual(len(self.t), 6)
        cases = {(r['case'], r['assumed_ex_date']): r for r in self.t}
        first = cases[('UNCHANGED_ONE', '2020-10-08')]
        second = cases[('UNCHANGED_ONE', '2020-10-09')]
        self.assertEqual((first['new_right_component_08'], second['new_right_component_08']), ('0.52', '0'))
        self.assertEqual(first['new_right_component_at_2020_10_30'], second['new_right_component_at_2020_10_30'])
        self.assertEqual(Decimal(first['planned_new_payment_on_2020_11_02']), Decimal('0.52'))
        first = cases[('ILLUSTRATIVE_CHANGE', '2020-10-08')]
        second = cases[('ILLUSTRATIVE_CHANGE', '2020-10-09')]
        self.assertEqual(Decimal(first['new_right_component_at_2020_10_30']), Decimal('0.52'))
        self.assertEqual(Decimal(second['new_right_component_at_2020_10_30']), Decimal('0'))
        unknown = cases[('NO_INVARIANCE_PROOF', '2020-10-09')]
        self.assertEqual(unknown['quantity_09'], 'UNKNOWN')
        self.assertEqual(unknown['new_right_component_at_2020_10_30'], 'UNKNOWN')
        for row in self.t:
            self.assertEqual((row['scope'], row['authorization'], row['source_status']),
                             ('TEST_ONLY', 'NOT_GRANTED', 'STOP'))
            self.assertEqual((row['actual_credit'], row['available_cash'], row['full_nav']),
                             ('UNKNOWN', 'UNKNOWN', 'UNKNOWN'))
            self.assertEqual(row['candidate_known_by_event'], 'UNKNOWN')

    def test_every_read_input_is_pinned_and_tampering_stops(self):
        versions = self.result['input_versions']
        self.assertEqual(set(versions), {financial.HANDOFF, financial.KIT, financial.EVENTS,
                                         financial.SOURCE_EVENTS, financial.TERMS, financial.WINDOWS})
        for path, digest in versions.items():
            self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), digest)
        with tempfile.TemporaryDirectory() as temporary:
            dest = Path(temporary)
            for path in versions:
                target = dest / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, target)
            altered = dest / financial.TERMS
            altered.write_bytes(altered.read_bytes() + b' ')
            with self.assertRaises(financial.InputError) as caught:
                financial.build(dest)
            self.assertIn('input_sha256_mismatch', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
