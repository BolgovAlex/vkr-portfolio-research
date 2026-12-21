#!/usr/bin/env python3
"""Граничные случаи годовых входов, без рыночного расчета"""

import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


def event(**changes):
    value = dict(signal_date=datetime(2019, 12, 31), date=datetime(2020, 1, 2),
                 security_id='TEST', event_type='dividends',
                 event_status='cash_amount_and_payable_supported', cash_usd=0.0,
                 split_ratio=1.0, payable_on=datetime(2020, 2, 1), basis_failure=False,
                 cash_failure=False, cash_source_grade='conditional', v1_security_id='ID',
                 source_symbol='TEST', event_evidence='')
    value.update(changes)
    return value


class EventTests(unittest.TestCase):
    def test_confirmed_zero_and_missing_cash_are_distinct(self):
        good = run.normalize_event(event(), '2020-01-31')
        bad = run.normalize_event(event(cash_failure=True, payable_on=None,
                                        event_status='unresolved_cash_amount_or_payment'), '2020-01-31')
        self.assertEqual((good['cash_per_share_usd'], good['usability']), ('0.0', 'CONDITIONAL'))
        self.assertEqual((bad['source_cash_usd'], bad['cash_per_share_usd'], bad['usability']), ('0.0', '', 'STOP'))
        self.assertEqual((good['pay_after_window'], good['pay_after_year']), ('1', '0'))
        self.assertEqual((bad['pay_after_window'], bad['pay_after_year']), ('UNKNOWN', 'UNKNOWN'))
        self.assertEqual(good['cash_available'], 'UNKNOWN')

    def test_split_is_not_a_zero_dividend(self):
        split = run.normalize_event(event(event_type='splits', event_status='quantity_split_with_document',
                                          split_ratio=3.0, payable_on=None), '2020-01-31')
        self.assertEqual((split['cash_per_share_usd'], split['usability']), ('', 'CONDITIONAL'))
        self.assertEqual(split['cash_available'], 'NOT_APPLICABLE')
        self.assertEqual((split['split_ratio'], split['source_split_ratio'], split['pay_after_window']),
                         ('3.0', '3.0', 'NOT_APPLICABLE'))
        bad = run.normalize_event(event(event_type='splits', event_status='quantity_split_with_document',
                                        split_ratio=3.0, basis_failure=True), '2020-01-31')
        self.assertEqual(bad['usability'], 'STOP')
        self.assertEqual((bad['split_ratio'], bad['source_split_ratio'], bad['cash_available']),
                         ('', '3.0', 'UNKNOWN'))
        unresolved = run.normalize_event(event(event_type='splits',
                                               event_status='unresolved_basis_distribution_or_multiple_actions',
                                               split_ratio=1.0, basis_failure=True, payable_on=None), '2020-01-31')
        self.assertEqual((unresolved['split_ratio'], unresolved['pay_after_window'], unresolved['actual_payment']),
                         ('', 'UNKNOWN', 'UNKNOWN'))

    def test_bad_amount_and_pay_date_are_blocked(self):
        for changes in (dict(cash_usd=float('nan')), dict(cash_usd=-1),
                        dict(payable_on=datetime(2020, 1, 1)), dict(basis_failure=True)):
            self.assertEqual(run.normalize_event(event(**changes), '2020-01-31')['usability'], 'STOP')

    def test_exact_decimal_multiple_including_zeros(self):
        self.assertEqual(run.integer_multiple('78.72', '0.615'), '128')
        self.assertEqual(run.integer_multiple('0', '0.615'), '0')
        self.assertEqual(run.integer_multiple('0', '0'), 'UNDETERMINED')
        self.assertIsNone(run.integer_multiple('1', '0'))
        self.assertIsNone(run.integer_multiple('0.30000000000000000000000000001', '0.1'))


class SettlementTests(unittest.TestCase):
    def test_holiday_weekend_and_year_boundary(self):
        start = date(2020, 12, 24)
        calendar = {start + timedelta(days=n): (0, 0) for n in range(7)}
        for d in (28, 29, 30):
            calendar[date(2020, 12, d)] = (1, 1)
        self.assertEqual(run.settlement_dates(start, calendar), ('2020-12-29', '2020-12-29', '2020-12-30'))
        self.assertEqual(run.settlement_dates(date(2020, 12, 28), calendar), ('2020-12-30', '2020-12-30', 'UNKNOWN'))
        self.assertEqual(run.settlement_dates(date(2020, 12, 29), calendar), ('UNKNOWN', 'UNKNOWN', 'UNKNOWN'))

    def test_settlement_and_trading_calendars_are_distinct(self):
        sale = date(2020, 1, 2)
        calendar = {date(2020, 1, 3): (1, 1), date(2020, 1, 4): (0, 1),
                    date(2020, 1, 5): (0, 0), date(2020, 1, 6): (1, 1)}
        self.assertEqual(run.settlement_dates(sale, calendar), ('2020-01-04', '2020-01-06', '2020-01-06'))

    def test_missing_day_cannot_be_skipped(self):
        sale = date(2020, 1, 2)
        calendar = {date(2020, 1, 3): (1, 1), date(2020, 1, 5): (1, 1)}
        self.assertEqual(run.settlement_dates(sale, calendar), ('UNKNOWN', 'UNKNOWN', 'UNKNOWN'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
