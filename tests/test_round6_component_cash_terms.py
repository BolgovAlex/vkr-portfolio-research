from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research.algorithm_growth.round6.component_cash_terms import run
from research.algorithm_growth.round6.coverage.cash_effect import compare, LAYER
from research.algorithm_growth.round6.issuer_cash_terms_followup import run as terms_check


class ComponentCashTermsTest(unittest.TestCase):
    def test_record_date_on_market_holiday_still_requires_the_correct_ex_date(self):
        fields = 'date,security_id,symbol,pay_date,amount_usd,source_url,evidence_grade,record_date,legal_security_id\n'
        row = '2021-12-22,CUSIP.751212101,RL,2022-01-07,0.6875,https://example.com/terms,issuer,2021-12-24,CUSIP.751212101\n'
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'terms.csv'
            source.write_text(fields + row)
            self.assertEqual(terms_check.check_terms(source), {'RL': 1})
            source.write_text(fields + row.replace('2021-12-22', '2021-12-23'))
            with self.assertRaises(AssertionError):
                terms_check.check_terms(source)

    def test_one_right_requires_a_shared_payment_date(self):
        fields = 'date,security_id,symbol,record_date,pay_date,component,amount_usd,source_url\n'
        regular = '2021-06-24,CUSIP.084423102,WRB,2021-06-25,2021-07-06,regular,0.13,https://example.com/terms\n'
        special = '2021-06-24,CUSIP.084423102,WRB,2021-06-25,2021-07-06,special,0.50,https://example.com/terms\n'
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'components.csv'
            source.write_text(fields + regular + special)
            terms, counts = run.component_terms(source)
            self.assertEqual(len(terms), 1)
            self.assertEqual(Decimal(terms[0]['amount_usd']), Decimal('0.63'))
            self.assertEqual(counts, {('2021-06-24', 'CUSIP.084423102'): 2})
            source.write_text(fields + regular + special.replace('2021-07-06', '2021-07-07'))
            with self.assertRaises(AssertionError):
                run.component_terms(source)

    def test_last_resolved_right_removes_reporting_key(self):
        gates = dict.fromkeys(('entry_support_complete', 'optimistic_own_roster_support_complete',
                              'conservative_inventory_support_complete'), 0)
        key = 'possible_off_roster_unresolved_right'
        before = {'source_sha256': {}, 'cash_counts_full_release': {'cash_terms_applied': 0}, 'windows': [],
                  'counts_by_layers': {LAYER: {**gates, 'unique_missing_keys': {key: 1}}}}
        after = {**before, 'source_sha256': {'terms.csv': 'digest'},
                 'cash_counts_full_release': {'cash_terms_applied': 1},
                 'counts_by_layers': {LAYER: {**gates, 'unique_missing_keys': {}}}}
        result = compare(before, after, ('terms.csv',), 1)
        self.assertEqual(result['unique_unresolved_rights'][key], {'before': 1, 'after': 0})
