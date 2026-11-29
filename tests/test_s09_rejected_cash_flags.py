from collections import namedtuple
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research.algorithm_growth.round6.coverage.run import reject_unresolved_cash_flags, unresolved_right

DAY = date(2020, 12, 24)
HCA = 'CUSIP.40412C101'
SOURCE = 'https://www.sec.gov/Archives/example'
Event = namedtuple(
    'Event', 'source_symbol event_type cash_failure basis_failure split_ratio cash_usd payable_on '
    'event_status event_evidence cash_source_grade',
)


class RejectedCashFlagsTest(unittest.TestCase):
    def setUp(self):
        self.case = Event('HCA', 'dividends', True, False, 1, 0, None, 'unresolved', '', '')
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'reviewed.csv'
        self.write_flags()

    def write_flags(self, other=''):
        self.path.write_text(f'date,security_id,symbol,source_url\n{DAY},{HCA},HCA,{SOURCE}\n{other}')

    def test_dismissed_flag_neither_creates_cash_nor_blocks_the_hold(self):
        actions = {DAY: {HCA: self.case}}
        self.assertEqual(reject_unresolved_cash_flags(actions, (self.path,)), 1)
        event = actions[DAY][HCA]
        self.assertFalse(unresolved_right(DAY, event))
        self.assertEqual((event.cash_usd, event.payable_on, event.split_ratio), (0, None, 1))
        self.assertEqual((event.event_status, event.event_evidence), ('rejected_vendor_dividend', SOURCE))

    def test_mixed_action_or_confirmed_distribution_cannot_be_dismissed(self):
        for bad in (self.case._replace(event_type='splits', basis_failure=True),
                    self.case._replace(cash_failure=False, cash_usd=1, payable_on=DAY),
                    self.case._replace(cash_usd=1)):
            other = 'CUSIP.other'
            self.write_flags(f'{DAY},{other},HCA,{SOURCE}\n')
            actions = {DAY: {HCA: self.case, other: bad}}
            with self.subTest(event=bad), self.assertRaisesRegex(ValueError, 'standalone unresolved dividend'):
                reject_unresolved_cash_flags(actions, (self.path,))
            self.assertEqual(actions, {DAY: {HCA: self.case, other: bad}})


if __name__ == '__main__':
    unittest.main()
