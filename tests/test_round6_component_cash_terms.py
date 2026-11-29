from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research.algorithm_growth.round6.component_cash_terms import run
from research.algorithm_growth.round6.coverage.cash_effect import compare, LAYER


class ComponentCashTermsTest(unittest.TestCase):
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
