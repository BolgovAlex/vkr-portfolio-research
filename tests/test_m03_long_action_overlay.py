from collections import namedtuple
from datetime import date
from types import SimpleNamespace
import unittest

import pandas as pd

from tools.s09 import m03_long_actions as actions


Event = namedtuple('Event', 'source_symbol event_type split_ratio basis_failure cash_failure cash_usd payable_on '
                    'event_status event_evidence cash_source_grade')
EX = date(2017, 5, 22)
PRIOR = date(2017, 5, 19)
ISSUE = 'CUSIP.929160109'


def fixture(tier=actions.ISSUER, **changes):
    review = {
        'security_id': ISSUE, 'ticker': 'VMC', 'ex_date': EX.isoformat(),
        'amount_usd': '0.25', 'declared_date': '2017-05-12', 'record_date': '2017-05-24',
        'pay_date': '2017-06-09', 'tier': tier, 'primary_url': 'https://example.org/issuer-release',
        'ex_date_witness': 'archived market record',
    }
    event = Event('VMC', 'dividends', 1, False, True, 0.0, pd.NaT,
                  'unresolved_cash_amount_or_payment', '', '')
    return {EX: {ISSUE: event}, PRIOR: {}}, SimpleNamespace(**{**review, **changes})


class CashOverlayTests(unittest.TestCase):
    def test_changes_only_dated_events_and_is_idempotent(self):
        original, review = fixture()
        result = actions.apply_cash_overlay(original, (review,))
        self.assertIs(result[PRIOR], original[PRIOR])
        self.assertTrue(original[EX][ISSUE].cash_failure)
        self.assertFalse(result[EX][ISSUE].cash_failure)
        self.assertEqual(result[EX][ISSUE].payable_on, pd.Timestamp('2017-06-09'))
        self.assertEqual(result[EX][ISSUE].cash_usd, 0.25)
        self.assertEqual(result, actions.apply_cash_overlay(result, (review,)))

    def test_market_dates_require_an_explicit_variant(self):
        original, review = fixture(actions.MARKET)
        self.assertEqual(original, actions.apply_cash_overlay(original, (review,)))
        accepted = actions.apply_cash_overlay(original, (review,), include_market=True)
        self.assertEqual(accepted[EX][ISSUE].cash_source_grade, actions.MARKET)

    def test_missing_dates_duplicate_and_existing_conflict_are_rejected(self):
        original, review = fixture()
        for changed in ({'ex_date': '2017-05-23'}, {'record_date': '2017-05-21'},
                        {'declared_date': '2017-05-23'}, {'ticker': 'OTHER'}, {'amount_usd': 'NaN'}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                actions.apply_cash_overlay(original, (SimpleNamespace(**{**vars(review), **changed}),))
        with self.assertRaises(ValueError):
            actions.apply_cash_overlay(original, (review, review))
        accepted = actions.apply_cash_overlay(original, (review,))
        with self.assertRaises(ValueError):
            actions.apply_cash_overlay(accepted, (SimpleNamespace(**{**vars(review), 'amount_usd': '0.24'}),))

    def test_distribution_cannot_be_relabelled_as_cash(self):
        original, review = fixture()
        original[EX][ISSUE] = original[EX][ISSUE]._replace(basis_failure=True, split_ratio=2)
        with self.assertRaises(ValueError):
            actions.apply_cash_overlay(original, (review,))


if __name__ == '__main__':
    unittest.main()
