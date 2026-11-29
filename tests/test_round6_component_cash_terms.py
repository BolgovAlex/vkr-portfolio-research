from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research.algorithm_growth.round6.component_cash_terms import run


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
