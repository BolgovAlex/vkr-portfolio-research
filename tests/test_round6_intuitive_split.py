from collections import namedtuple
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage


EX = date(2021, 10, 5)
ISSUE = 'CUSIP.46120E602'
Event = namedtuple('Event', (
    'source_symbol', 'event_type', 'basis_failure', 'cash_failure', 'cash_usd',
    'split_ratio', 'event_evidence', 'event_status', 'payable_on',
))


class ConfirmedSplitCoverageTest(unittest.TestCase):
    def test_confirmed_forward_split_keeps_valuation_price_out_of_execution(self):
        event = Event('ISRG', 'splits', True, False, 0, 1, '', 'unresolved', pd.NaT)
        actions = {EX: {ISSUE: event}}
        with TemporaryDirectory() as folder:
            terms = Path(folder) / 'terms.csv'
            terms.write_text('date,security_id,symbol,ratio,source_url\n'
                             f'{EX},{ISSUE},ISRG,3,https://infomemo.theocc.com/infomemos?number=49297\n')
            with self.assertRaises(AssertionError):
                coverage.split_supplement(actions, terms, {})
            self.assertEqual(actions[EX][ISSUE], event)

            coverage.split_supplement(actions, terms, {EX: {ISSUE}})
        empty_index = pd.MultiIndex.from_tuples([], names=['date', 'security_id'])
        marks = pd.DataFrame({'nominal_close_candidate_usd': pd.Series(dtype='float64')}, index=empty_index)
        trades = {(EX, ISSUE)}
        before = coverage.layer_of(marks, {EX: {ISSUE: event}}, trades, trades, set())
        after = coverage.layer_of(marks, actions, trades, trades, set())

        self.assertEqual(actions[EX][ISSUE].split_ratio, 3)
        self.assertEqual(before.bad_rights, {EX: {ISSUE}})
        self.assertEqual(after.bad_rights, {})
        self.assertEqual(after.not_openable, before.not_openable)
        self.assertEqual(after.buy_eligible, before.buy_eligible)
        self.assertEqual(after.sell_eligible, before.sell_eligible)
        self.assertEqual(after.marks, {})
